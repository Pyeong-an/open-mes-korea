defmodule FactoryLab.MaintenanceController do
  @moduledoc "Append-only simulated maintenance history. No device commands."
  use OpenMesWeb, :controller
  alias OpenMes.Repo

  @identity ~w(run_id equipment_id lane event_id revision)
  @transitions %{
    "open" => ~w(acknowledged),
    "acknowledged" => ~w(approved deferred rejected),
    "deferred" => ~w(open),
    "approved" => ~w(queued),
    "queued" => ~w(repairing),
    "repairing" => ~w(recovered),
    "recovered" => ~w(closed)
  }
  @statuses Map.keys(@transitions) ++ ~w(closed rejected)
  @max_tick 9_000_000_000_000_000

  def create(conn, _) do
    with %{"event" => body} = params when map_size(params) == 1 and is_binary(body) and
                                          byte_size(body) <= 24_000 <- conn.body_params,
         {:ok, event} <- Jason.decode(body),
         true <- valid?(event) do
      digest = :crypto.hash(:sha256, body) |> Base.encode16(case: :lower)

      case Repo.transaction(fn -> append(event, digest, body) end) do
        {:ok, _} ->
          receipt = event |> Map.take(@identity) |> Map.put("sha256", digest)
          json(conn, receipt)

        {:error, :conflict} ->
          conn |> put_status(409) |> json(%{error: "maintenance_conflict"})

        {:error, _} ->
          invalid(conn)
      end
    else
      _ -> invalid(conn)
    end
  end

  def show(conn, %{"run_id" => run} = params) do
    with true <- uuid?(run),
         {:ok, cursor} <- number(Map.get(params, "after", "0"), 0, @max_tick),
         {:ok, limit} <- number(Map.get(params, "limit", "100"), 1, 100) do
      result =
        Repo.query!(
          """
          SELECT seq, body FROM factory_lab_maintenance
          WHERE run_id=$1 AND seq>$2 ORDER BY seq LIMIT $3
          """,
          [run, cursor, limit + 1]
        )

      {page, rest} = Enum.split(result.rows, limit)
      [next | _] = List.last(page, [cursor])
      events = for [_, body] <- page, do: Jason.decode!(body)
      json(conn, %{events: events, next: next, more: rest != []})
    else
      _ -> invalid(conn)
    end
  end

  defp number(raw, min, max) when is_binary(raw) and byte_size(raw) <= 16 do
    case Integer.parse(raw) do
      {n, ""} when n >= min and n <= max -> {:ok, n}
      _ -> :error
    end
  end

  defp number(_, _, _), do: :error

  defp uuid?(id), do: is_binary(id) and Regex.match?(~r/\A[0-9a-f]{32}\z/, id)

  defp text?(s),
    do: is_binary(s) and String.trim(s) != "" and not String.contains?(s, <<0>>)

  defp valid?(%{
         "run_id" => run,
         "equipment_id" => station,
         "lane" => lane,
         "event_id" => event,
         "revision" => revision,
         "tick" => tick,
         "status" => status,
         "model" => model,
         "evidence" => evidence
       } = row) do
    uuid?(run) and uuid?(event) and text?(station) and byte_size(station) <= 255 and
      lane in 1..1_000_000 and revision in 1..2_000_000_000 and tick in 0..@max_tick and
      status in @statuses and text?(model) and is_map(evidence) and
      (status != "rejected" or text?(row["reason"])) and
      (status != "deferred" or
         (row["revisit"] in 1..@max_tick and row["revisit"] > tick))
  end

  defp valid?(_), do: false

  defp append(event, digest, body) do
    # Serialize the stream in commit order, including simultaneous first posts.
    # This also makes the cursor in show/2 safe against out-of-order commits.
    Repo.query!("SELECT pg_advisory_xact_lock(74193302)")
    key = Enum.map(@identity, &Map.fetch!(event, &1))

    existing =
      Repo.query!(
        """
        SELECT sha256 FROM factory_lab_maintenance
        WHERE run_id=$1 AND equipment_id=$2 AND lane=$3 AND event_id=$4 AND revision=$5
        """,
        key
      )

    case existing.rows do
      [[^digest]] -> :ok
      [] -> insert(key, event, digest, body)
      _ -> Repo.rollback(:conflict)
    end
  end

  defp insert(key, row, digest, body) do
    previous =
      Repo.query!(
        """
        SELECT revision, tick, status FROM factory_lab_maintenance
        WHERE run_id=$1 AND equipment_id=$2 AND lane=$3 AND event_id=$4
        ORDER BY revision DESC LIMIT 1
        """,
        Enum.take(key, 4)
      )

    unless follows?(previous.rows, row), do: Repo.rollback(:conflict)

    Repo.query!(
      """
      INSERT INTO factory_lab_maintenance
        (run_id,equipment_id,lane,event_id,revision,tick,status,sha256,body)
      VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
      """,
      key ++ [row["tick"], row["status"], digest, body]
    )
  end

  defp follows?([], row), do: row["revision"] == 1 and row["status"] == "open"

  defp follows?([[revision, tick, status]], row) do
    next = Map.get(@transitions, status, [])
    row["revision"] == revision + 1 and row["tick"] >= tick and
      (row["status"] in next or (next != [] and row["status"] == "closed" and text?(row["reason"])))
  end

  defp invalid(conn), do: conn |> put_status(422) |> json(%{error: "invalid_maintenance"})
end
