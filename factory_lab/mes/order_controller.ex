defmodule FactoryLab.OrderController do
  @moduledoc false
  use OpenMesWeb, :controller

  def create(conn, _) do
    case conn.body_params do
      %{"run_id" => id, "target" => target, "product_name" => name, "rejected" => ng} = body
      when (map_size(body) == 4 or (map_size(body) == 5 and is_map_key(body, "trace"))) and
             is_binary(name) and target in 1..10_000 and ng in 0..100_000 ->
        if String.trim(name) != "" and String.length(name) <= 30 do
          execute(conn, id, {:studio, target, name, ng}, body["trace"])
        else
          invalid(conn)
        end

      %{"run_id" => id, "target" => target} = body
      when map_size(body) == 2 and target in 1..100_000 ->
        execute(conn, id, {:create, target})

      _ ->
        invalid(conn)
    end
  end

  def show(conn, %{"run_id" => id}), do: execute(conn, id, :show)

  def complete(conn, %{"run_id" => id}) do
    case conn.body_params do
      %{"good" => good, "rejected" => rejected} = body
      when map_size(body) == 2 and good in 1..100_000 and rejected in 0..100_000 ->
        execute(conn, id, {:complete, good, rejected})

      _ ->
        invalid(conn)
    end
  end

  defp execute(conn, id, command, trace \\ nil) do
    if is_binary(id) and Regex.match?(~r/\A[0-9a-f]{32}\z/, id) do
      case FactoryLab.Orders.execute(id, command, trace) do
        {:ok, data} -> json(conn, data)
        {:error, :not_found} -> conn |> put_status(404) |> json(%{error: "order_not_found"})
        {:error, _} -> conn |> put_status(409) |> json(%{error: "order_conflict"})
      end
    else
      invalid(conn)
    end
  end

  defp invalid(conn), do: conn |> put_status(422) |> json(%{error: "invalid_order"})
end
