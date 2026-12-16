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
  @item_code "LAB-ASSEMBLY"
  @prefix "LAB-STUDIO-"
  @process_code "LAB-INSPECTION"

  def execute(run_id, command, trace \\ nil) do
    Repo.transaction(fn ->
      # Serialize this small lab's commands, including simultaneous first-run
      # seeding and POST retries. The lock lives only until commit or rollback.
      # The unique MES order number survives process/container restarts.
      Repo.query!("SELECT pg_advisory_xact_lock(74193301)")
      number = "LAB-" <> run_id

      order =
        case {Repo.get_by(WorkOrder, work_order_no: number), command} do
          {nil, {:create, target}} -> start(number, target, @item_code, "가상 조립품")
          {nil, {:studio, target, name, _}} -> start(number, target, studio_code(name), name)
          {nil, _} -> Repo.rollback(:not_found)
          {existing, _} -> existing
        end

      data = read_back(order, run_id)
      case command do
        {:studio, _, _, ng} -> FactoryLab.Trace.save(data, trace, ng)
        _ -> :ok
      end
      apply_command(data, command)
    end)
  end

  defp studio_code(name) do
    hash = :crypto.hash(:sha256, name) |> Base.encode16() |> binary_part(0, 20)
    @prefix <> hash
  end

  defp start(number, target, code, name) do
    item =
      Repo.get_by(Item, item_code: code) ||
        must(
          MasterData.create_item(
            %{item_code: code, name: name, item_type: "product", unit: "EA"},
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
  defp apply_command(%{target: n, item_code: @item_code} = data, {:create, n}), do: data

  # Studio experiments are local until explicitly published to this lab.
  # The complete order and final result commit together in the outer transaction.
  defp apply_command(%{target: n, product_name: name} = data, {:studio, n, name, ng}) do
    if data.item_code != studio_code(name), do: Repo.rollback(:conflict)
    apply_command(data, {:complete, n, ng})
  end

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
      defect = %{production_result_id: result.id, defect_code: data.defect_code, quantity: rejected}
      must(Production.record_defect(defect, @actor))
    end

    must(Production.complete_operation(op.id, @actor))
    order = must(Production.complete_work_order(data.work_order_id, @actor))
    read_back(order, data.run_id)
  end

  defp apply_command(_, _), do: Repo.rollback(:conflict)

  # Refuse to overwrite or silently accept an externally modified order.
  defp read_back(order, run_id) do
    with %{item_code: code, name: name} <- MasterData.get_item(order.item_id),
         true <- code == @item_code or code == studio_code(name),
         [op | extra] <- Production.list_operations(order.id),
         %{process_code: @process_code} <- MasterData.get_process(op.process_id) do
      data = %{
        item_code: code,
        trace: FactoryLab.Trace.summary(run_id, extra),
        product_name: name,
        defect_code: if(code == @item_code, do: "VISION_NG", else: "SIM_NG"),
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

          unless good == data.target and valid_defects?(defects, rejected, data.defect_code),
            do: Repo.rollback(:conflict)

          %{data | result_id: result.id, good: good, rejected: rejected}

        _ ->
          Repo.rollback(:conflict)
      end
    else
      _ -> Repo.rollback(:conflict)
    end
  end

  defp valid_defects?([], 0, _), do: true

  defp valid_defects?([%{defect_code: code, quantity: qty}], n, code) when n > 0,
    do: Decimal.equal?(qty, n)

  defp valid_defects?(_, _, _), do: false

  defp count(value) do
    if Decimal.integer?(value), do: Decimal.to_integer(value), else: Repo.rollback(:conflict)
  end

  defp must({:ok, record}), do: record
  defp must({:error, _}), do: Repo.rollback(:conflict)
end
