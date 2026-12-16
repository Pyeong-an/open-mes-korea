defmodule FactoryLab.Orders do
  @moduledoc """
  One work order per simulation run, with one final inspection operation.
  Every mutation goes through the existing audited MES contexts. The device
  token authenticates this lab connection but never becomes an audit ID.
  """
  alias OpenMes.{MasterData, Production, Repo}
  alias OpenMes.MasterData.{Item, Process}
  alias OpenMes.Production.WorkOrder

  @actor "factory-lab"
  @defect_code "VISION_NG"
  @item_code "LAB-ASSEMBLY"
  @process_code "LAB-INSPECTION"

  def execute(run_id, command) do
    Repo.transaction(fn ->
      # Serialize this small lab's commands, including simultaneous first-run
      # seeding and POST retries. The lock lives only until commit or rollback.
      # The unique MES order number survives process/container restarts.
      Repo.query!("SELECT pg_advisory_xact_lock(74193301)")
      number = "LAB-" <> run_id

      order =
        case {Repo.get_by(WorkOrder, work_order_no: number), command} do
          {nil, {:create, target}} -> start(number, target)
          {nil, _} -> Repo.rollback(:not_found)
          {existing, _} -> existing
        end

      data = read_back(order, run_id)
      apply_command(data, command)
    end)
  end

  defp start(number, target) do
    item =
      Repo.get_by(Item, item_code: @item_code) ||
        must(
          MasterData.create_item(
            %{item_code: @item_code, name: "가상 조립품", item_type: "product", unit: "EA"},
            @actor
          )
        )

    process =
      Repo.get_by(Process, process_code: @process_code) ||
        must(MasterData.create_process(%{process_code: @process_code, name: "최종 외관 검사"}, @actor))

    if not (item.active and process.active), do: Repo.rollback(:inactive)

    attrs = %{work_order_no: number, item_id: item.id, planned_quantity: target}
    order = must(Production.create_work_order(attrs, @actor))
    must(Production.release_work_order(order.id, @actor))
    running = must(Production.start_work_order(order.id, @actor))
    attrs = %{work_order_id: order.id, process_id: process.id, sequence: 1}
    op = must(Production.create_operation(attrs, @actor))
    must(Production.ready_operation(op.id, @actor))
    must(Production.start_operation(op.id, @actor))
    running
  end

  defp apply_command(data, :show), do: data
  defp apply_command(%{target: n} = data, {:create, n}), do: data

  defp apply_command(%{status: "completed", good: n, rejected: r} = data, {:complete, n, r}),
    do: data

  defp apply_command(%{status: "in_progress", target: n} = data, {:complete, n, rejected}) do
    op = Production.get_operation(data.operation_id)

    attrs = %{
      operation_id: op.id,
      good_quantity: n,
      defect_quantity: rejected,
      started_at: op.started_at,
      ended_at: DateTime.utc_now()
    }

    result = must(Production.create_production_result(attrs, @actor))

    if rejected > 0 do
      defect = %{production_result_id: result.id, defect_code: @defect_code, quantity: rejected}
      must(Production.record_defect(defect, @actor))
    end

    must(Production.complete_operation(op.id, @actor))
    order = must(Production.complete_work_order(data.work_order_id, @actor))
    read_back(order, data.run_id)
  end

  defp apply_command(_, _), do: Repo.rollback(:conflict)

  # Refuse to overwrite or silently accept an externally modified order.
  defp read_back(order, run_id) do
    with %{item_code: @item_code} <- MasterData.get_item(order.item_id),
         [op] <- Production.list_operations(order.id),
         %{process_code: @process_code} <- MasterData.get_process(op.process_id) do
      data = %{
        run_id: run_id,
        work_order_no: order.work_order_no,
        work_order_id: order.id,
        operation_id: op.id,
        status: order.status,
        target: count(order.planned_quantity),
        good: 0,
        rejected: 0,
        result_id: nil
      }

      case {order.status, op.status, Production.list_production_results(op.id)} do
        {"in_progress", "running", []} ->
          data

        {"completed", "completed", [result]} ->
          good = count(result.good_quantity)
          rejected = count(result.defect_quantity)
          defects = Production.list_defect_records(result.id)

          unless good == data.target and valid_defects?(defects, rejected),
            do: Repo.rollback(:conflict)

          %{data | result_id: result.id, good: good, rejected: rejected}

        _ ->
          Repo.rollback(:conflict)
      end
    else
      _ -> Repo.rollback(:conflict)
    end
  end

  defp valid_defects?([], 0), do: true

  defp valid_defects?([%{defect_code: @defect_code, quantity: qty}], n),
    do: Decimal.equal?(qty, n)

  defp valid_defects?(_, _), do: false

  defp count(value) do
    if Decimal.integer?(value), do: Decimal.to_integer(value), else: Repo.rollback(:conflict)
  end

  defp must({:ok, record}), do: record
  defp must({:error, _}), do: Repo.rollback(:conflict)
end
