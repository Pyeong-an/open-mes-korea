frames = String.to_integer(System.fetch_env!("LAB_BENCH_FRAMES"))
passes = String.to_integer(System.fetch_env!("LAB_BENCH_PASSES"))
repeats = String.to_integer(System.fetch_env!("LAB_BENCH_REPEATS"))
stamp = System.fetch_env!("LAB_BENCH_CLOCK")
{:ok, expected_time, 0} = DateTime.from_iso8601(stamp)
nil = Process.whereis(OpenMes.Repo)
digest = fn bytes -> :crypto.hash(:sha256, bytes) |> Base.encode16(case: :lower) end

# The input timestamp is shared by all images in one run. Verify the parsed
# time, then omit it and the validator's wall-clock ingestion time from hashes.
frame = for id <- ~w(FEED-01 PRESS-02 PACK-03), {key, unit, value} <-
            [{"temp", "°C", 41.2}, {"vibration", "mm/s", 0.123}, {"noise", "dBA", 62.0},
             {"power", "kW", 1.8}, {"anomaly_score", "points", 28.4}] do
  %{equipment_id: id, metric_key: key, unit: unit, value: value, measured_at: stamp,
    work_order_id: "dc89acf1-122e-42ae-b106-223feb94568e",
    meta: %{run_id: "0123456789abcdef0123456789abcdef", tick: 47, simulated: true}}
end |> Jason.encode!()
validate = fn ->
  Enum.reduce(1..frames, <<>>, fn _, acc ->
    normalized = for raw <- Jason.decode!(frame) do
      {:ok, row} = OpenMes.Ingest.Validator.validate(raw)
      ^expected_time = row.measured_at
      %DateTime{} = row.ingested_at
      true = row.meta["simulated"]
      [row.equipment_id, row.metric_key, row.unit, row.value, row.quality,
       row.work_order_id, row.meta["run_id"], row.meta["tick"]]
    end
    15 = length(normalized)
    :crypto.hash(:sha256, [acc, Jason.encode_to_iodata!(normalized)])
  end) |> Base.encode16(case: :lower)
end

# Replaying a trace with its known digest uses the real idempotency branch;
# neither publish/5 nor the database-backed summary lookup is invoked.
lots = for i <- 1..256 do
  %{id: "M1-#{i}", index: 0, name: "steel", qty: 4, used: 4, remaining: 0,
    received_at: i, per_unit: 1, first: i*4-3, last: i*4}
end
shipments = for i <- 1..256 do
  %{id: "F#{i}", tick: i*30, qty: 4, first: i*4-3, last: i*4,
    inputs: [%{id: "M1-#{i}", qty: 4}]}
end
encoded = Jason.encode!(%{lots: lots, shipments: shipments, scrap: [], reworked: [],
    stations: [%{id: "s1", name: "press", processed: 1024, good: 1024, scrap: 0, rework: 0}]})
sha = digest.(encoded)
trace = fn ->
  Enum.each(1..passes, fn _ ->
    :ok = FactoryLab.Trace.save(%{trace: %{sha256: sha}}, encoded, 0)
  end)
  sha
end
compressed = :zlib.gzip(encoded)
^encoded = :zlib.gunzip(compressed)
sample = fn ->
  m = :erlang.memory()
  %{total: m[:total], processes_used: m[:processes_used], binary: m[:binary], code: m[:code]}
end
measure = fn f ->
  :erlang.garbage_collect()
  {:reductions, before} = Process.info(self(), :reductions)
  {us, signature} = :timer.tc(f)
  {:reductions, after_count} = Process.info(self(), :reductions)
  %{us: us, reductions: after_count-before, signature: signature, memory: sample.()}
end
measure.(trace)
measure.(validate)
:erlang.garbage_collect()
ready = sample.()
results = for _ <- 1..repeats do
  %{validate: measure.(validate), trace: measure.(trace)}
end
:erlang.garbage_collect()
after_gc = sample.()
nil = Process.whereis(OpenMes.Repo)
report = %{otp: System.otp_release(), elixir: System.version(), schedulers: System.schedulers_online(),
  frame_bytes: byte_size(frame), rows: frames*15, trace_bytes: byte_size(encoded), passes: passes,
  gzip_bytes: byte_size(compressed), ready: ready, after_gc: after_gc, results: results}
IO.puts("BENCHMARK=" <> Jason.encode!(report))
