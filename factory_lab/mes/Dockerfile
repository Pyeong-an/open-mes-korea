# Local order and ingest target. Keep build tools and sources out of the runner.
FROM elixir:1.18.4 AS builder
ENV MIX_ENV=prod
WORKDIR /work/open_mes
RUN mix local.hex --force && mix local.rebar --force
COPY open_mes_extension_api/mix.exs /work/open_mes_extension_api/
COPY open_mes_extension_api/lib /work/open_mes_extension_api/lib
COPY open_mes_ext_demo/mix.exs /work/open_mes_ext_demo/
COPY open_mes_ext_demo/lib /work/open_mes_ext_demo/lib
COPY open_mes/mix.exs open_mes/mix.lock ./
COPY open_mes/config/config.exs ./config/
# RouterMount discovers /ingest/* at compile time. Runtime flags alone
# cannot enable routes missing from a previously compiled production image.
COPY factory_lab/mes/lab.exs ./config/prod.exs
RUN mix deps.get --only prod --check-locked && mix deps.compile
COPY open_mes/lib ./lib
COPY open_mes/priv ./priv
# Only this image adds the route descriptor to the existing demo path
# dependency. RouterMount discovers it before Phoenix compiles its router.
COPY factory_lab/mes/extension.ex /work/open_mes_ext_demo/lib/factory_lab_extension.ex
COPY factory_lab/mes/orders.ex factory_lab/mes/order_controller.ex ./lib/factory_lab/
COPY factory_lab/mes/measurement_controller.ex factory_lab/mes/trace.ex ./lib/factory_lab/
COPY factory_lab/mes/20261216000000_create_lab_records.exs ./priv/repo/migrations/
RUN mix deps.compile open_mes_ext_demo --force && mix compile && mix phx.routes | grep -F '/lab/orders'
COPY open_mes/config/runtime.exs ./config/
RUN mix release

# Match the builder's Debian generation for ERTS, OpenSSL and native libraries.
FROM debian:trixie-slim
RUN --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl libncurses6 libstdc++6 openssl
WORKDIR /app
COPY --from=builder --chown=nobody:nogroup /work/open_mes/_build/prod/rel/open_mes ./
# Load modules on demand and keep the small local workload on two schedulers.
# The settings are defaults and can be overridden at runtime.
ENV LANG=C.UTF-8 RELEASE_MODE=interactive RELEASE_DISTRIBUTION=none POOL_SIZE=3 \
    ERL_FLAGS="+S 2:2 +SDcpu 1 +SDio 2 +sbwt none +sbwtdcpu none +sbwtdio none"
USER nobody
CMD ["sh", "-ec", "SECRET_KEY_BASE=$(openssl rand -hex 64); export SECRET_KEY_BASE; bin/open_mes eval 'OpenMes.Release.migrate()'; export PHX_SERVER=true; exec bin/open_mes start"]
