# Local order and ingest target. Compile the upstream Phoenix app and both
# path dependencies without building the website, assets or a release.
FROM elixir:1.18.4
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
RUN mix deps.compile open_mes_ext_demo --force && mix compile && mix phx.routes | grep -F '/lab/orders'
COPY open_mes/config/runtime.exs ./config/
CMD ["sh", "-ec", "SECRET_KEY_BASE=$(openssl rand -hex 64); export SECRET_KEY_BASE; mix ecto.migrate; exec mix phx.server"]
