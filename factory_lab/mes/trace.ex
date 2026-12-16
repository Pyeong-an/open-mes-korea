defmodule FactoryLab.Trace do
  @moduledoc """
  Publish FIFO allocations with the final order. Each shipment gets one
  completed packing operation so OpenMes.Lots.genealogy/1 can find exactly
  its inputs. Only the final inspection contributes to production totals.
  """
  alias OpenMes.{Repo, Lots, Production, MasterData}
  alias OpenMes.MasterData.{Item, Process}

  @actor "factory-lab"

  def summary(id, extra) do
    case Repo.query!("SELECT sha256, report, operations FROM factory_lab_traces WHERE run_id=$1", [id]).rows do
      [] when extra == [] -> nil
      [[digest, report, ids]] ->
        check(Enum.map(extra, & &1.id) == ids and Enum.all?(extra, &(&1.status == "completed")))
        %{sha256: digest, lots: length(report["lots"]), shipments: length(ids),
          stations: length(report["stations"])}
      _ -> Repo.rollback(:trace)
    end
  end

  def save(data, nil, _), do: check(is_nil(data.trace))

  def save(data, encoded, rejected) when is_binary(encoded) and byte_size(encoded) <= 1_000_000 do
    digest = :crypto.hash(:sha256, encoded) |> Base.encode16(case: :lower)
    if data.trace do
      check(data.trace.sha256 == digest)
    else
      check(data.status == "in_progress")
      with {:ok, %{"lots" => lots, "shipments" => shipments, "stations" => stations,
                   "scrap" => scrap} = report} <- Jason.decode(encoded),
           true <- is_list(lots) and length(lots) in 1..512,
           true <- is_list(shipments) and length(shipments) in 1..512,
           true <- is_list(stations) and length(stations) in 1..12,
           true <- is_list(scrap) and length(scrap) == rejected do
        materials = Enum.reduce(lots, %{}, &validate_lot/2)
        check(map_size(materials) == length(lots))
        bom = Map.new(lots, &{&1["index"], &1["per_unit"]})
        required = Map.new(bom, fn {index, n} -> {index, n*(data.target+rejected)} end)
        check(Enum.all?(lots, &(&1["per_unit"] == bom[&1["index"]])))
        check(amounts(lots, "used", materials) == required)
        check(Enum.all?(shipments, &valid_shipment?(&1, materials, bom)))
        check(Enum.sum(Enum.map(shipments, & &1["qty"])) == data.target)
        check(MapSet.size(MapSet.new(shipments, & &1["id"])) == length(shipments))
        publish(data, lots, shipments, report, digest)
      else
        _ -> Repo.rollback(:trace)
      end
    end
  end

  def save(_, _, _), do: Repo.rollback(:trace)

  defp validate_lot(%{"id" => id, "index" => idx, "name" => name, "qty" => qty, "used" => used,
                     "remaining" => left, "per_unit" => unit} = lot, acc)
       when is_binary(id) and is_binary(name) and idx in 0..7 and unit in 1..100 and
            qty in 0..100_000_000 and is_integer(used) and is_integer(left) do
    check(Regex.match?(~r/\AM[1-8]-[0-9]{1,8}\z/, id) and String.length(name) in 1..30 and
          used >= 0 and used <= qty and left == qty-used)
    Map.put(acc, id, lot)
  end
  defp validate_lot(_, _), do: Repo.rollback(:trace)

  defp valid_shipment?(%{"id" => id, "qty" => qty, "inputs" => items}, lots, bom)
       when is_binary(id) and qty in 1..10_000 and is_list(items) and length(items) in 1..512 do
    Regex.match?(~r/\AF[0-9]{1,8}\z/, id) and
      amounts(items, "qty", lots) == Map.new(bom, fn {i, n} -> {i, n*qty} end)
  end
  defp valid_shipment?(_, _, _), do: false

  defp amounts(rows, key, lots) do
    Enum.reduce(rows, %{}, fn row, acc ->
      with %{"id" => id, ^key => n} when n in 0..100_000_000 <- row,
           %{"index" => index} <- lots[id] do
        Map.update(acc, index, n, &(&1+n))
      else
        _ -> Repo.rollback(:trace)
      end
    end)
  end

  defp publish(data, lots, shipments, report, digest) do
    run = data.run_id
    prefix = "LAB-" <> run <> "-"
    product = Production.get_work_order(data.work_order_id).item_id
    stocks = Map.new(lots, fn row ->
      name = row["name"]
      code = "LAB-MAT-" <> (:crypto.hash(:sha256, name) |> Base.encode16() |> binary_part(0,20))
      item = Repo.get_by(Item, item_code: code) ||
        must(MasterData.create_item(%{item_code: code, name: name, item_type: "raw", unit: "EA"}, @actor))
      check(item.active and item.item_type == "raw")
      attrs = %{lot_no: prefix <> row["id"], item_id: item.id, lot_type: "raw", quantity: row["qty"]}
      {row["id"], must(Lots.receive_lot(attrs, @actor))}
    end)
    process = Repo.get_by(Process, process_code: "LAB-PACK") ||
      must(MasterData.create_process(%{process_code: "LAB-PACK", name: "가상 출하 배치"}, @actor))
    check(process.active)
    ids = shipments |> Enum.with_index(2) |> Enum.map(fn {ship, seq} ->
      op = must(Production.create_operation(%{work_order_id: data.work_order_id,
                                             process_id: process.id, sequence: seq}, @actor))
      must(Production.ready_operation(op.id, @actor))
      must(Production.start_operation(op.id, @actor))
      Enum.each(ship["inputs"], fn row -> consume(op.id, stocks[row["id"]].id, row["qty"]) end)
      attrs = %{lot_no: prefix <> ship["id"], item_id: product, lot_type: "product",
                quantity: ship["qty"], source_operation_id: op.id}
      must(Lots.produce_lot(attrs, @actor))
      must(Production.complete_operation(op.id, @actor))
      op.id
    end)
    # Units scrapped at inspection are charged there, never to a shipment.
    Enum.each(lots, fn row ->
      lot = Lots.get_lot(stocks[row["id"]].id)
      loss = Decimal.to_integer(lot.quantity) - row["remaining"]
      check(loss >= 0)
      if loss > 0, do: consume(data.operation_id, lot.id, loss)
    end)
    Repo.query!("INSERT INTO factory_lab_traces(run_id,sha256,report,operations) VALUES($1,$2,$3,$4)",
                [run, digest, report, ids])
  end

  defp consume(op, id, qty) do
    check(Lots.get_lot(id).status == "available" and qty > 0)
    must(Lots.consume_lot(op, id, qty, @actor))
  end

  defp check(true), do: :ok
  defp check(_), do: Repo.rollback(:trace)
  defp must({:ok, record}), do: record
  defp must(_), do: Repo.rollback(:trace)
end
