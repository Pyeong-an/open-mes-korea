import Config

# Used only inside the lab image. No dependency on the asset manifest.
config :logger, level: :info
config :open_mes, OpenMes.Ingest, enabled: true
config :open_mes, OpenMes.Connect.DureClaw, enabled: false
