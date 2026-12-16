defmodule FactoryLab.MeasurementController do
  @moduledoc "One durable receipt per simulated frame, in the same transaction as its 15 rows."
  use OpenMesWeb, :controller
  alias OpenMes.Repo
  alias OpenMes.Ingest.{Loader, Validator}

  @expected MapSet.new(for id <- ~w(FEED-01 PRESS-02 PACK-03),
                           key <- ~w(temp vibration noise power anomaly_score), do: {id, key})

  def create(conn, _) do
    with %{"batch" => body} when is_binary(body) and byte_size(body) <= 24_000 <- conn.body_params,
         {:ok, [%{"meta" => %{"run_id" => id, "tick" => t}} | _] = batch} <- Jason.decode(body),
         true <- is_binary(id) and Regex.match?(~r/\A[0-9a-f]{32}\z/, id),
         true <- is_integer(t) and t > 0 and t < 9_000_000_000_000_000,
         true <- length(batch) == 15 do
      digest = :crypto.hash(:sha256, body) |> Base.encode16(case: :lower)

      case Repo.transaction(fn -> persist(batch, id, t, digest) end) do
        {:ok, _} -> json(conn, %{run_id: id, tick: t, stored: 15, sha256: digest})
        {:error, :conflict} -> conn |> put_status(409) |> json(%{error: "frame_conflict"})
        {:error, _} -> invalid(conn)
      end
    else
      _ -> invalid(conn)
    end
  end

  defp persist(batch, id, t, digest) do
    inserted = Repo.query!("""
    INSERT INTO factory_lab_frames(run_id,tick,sha256) VALUES($1,$2,$3)
    ON CONFLICT (run_id,tick) DO NOTHING
    """, [id, t, digest])

    if inserted.num_rows == 0 do
      existing = Repo.query!("SELECT sha256 FROM factory_lab_frames WHERE run_id=$1 AND tick=$2", [id,t])
      if existing.rows != [[digest]], do: Repo.rollback(:conflict)
    else
      received = DateTime.utc_now() |> DateTime.to_iso8601()
      rows = Enum.map(batch, fn
        %{"meta" => %{"run_id" => ^id, "tick" => ^t, "simulated" => true},
          "value" => value} = raw when is_number(value) ->
          case Validator.validate(raw) do
            {:ok, row} -> row
            {:error, "skew_exceeded"} -> delayed(raw, received)
            _ -> Repo.rollback(:invalid)
          end
        _ -> Repo.rollback(:invalid)
      end)

      keys = MapSet.new(rows, &{&1.equipment_id, &1.metric_key})
      unless keys == @expected and length(Enum.uniq_by(rows, &{&1.measured_at, &1.work_order_id})) == 1,
        do: Repo.rollback(:invalid)
      {:ok, 15} = Loader.bulk_insert(rows)
    end
  end

  # An offline demo can be older than the one-day device clock window.
  # Mark it uncertain and keep its original timestamp separately.
  defp delayed(%{"measured_at" => ts} = raw, received) when is_binary(ts) do
    with {:ok, original, _} <- DateTime.from_iso8601(ts),
         true <- DateTime.compare(original, DateTime.utc_now()) == :lt,
         delayed = raw |> put_in(["meta", "original_measured_at"], ts)
                       |> Map.put("measured_at", received)
                       |> Map.put("quality", "uncertain"),
         {:ok, row} <- Validator.validate(delayed) do
      row
    else
      _ -> Repo.rollback(:invalid)
    end
  end

  defp delayed(_, _), do: Repo.rollback(:invalid)
  defp invalid(conn), do: conn |> put_status(422) |> json(%{error: "invalid_frame"})
end
