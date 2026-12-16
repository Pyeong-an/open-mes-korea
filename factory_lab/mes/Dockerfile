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
COPY factory_lab/mes/maintenance_controller.ex ./lib/factory_lab/
COPY factory_lab/mes/20261216000000_create_lab_records.exs ./priv/repo/migrations/
COPY factory_lab/mes/20261216000001_create_lab_maintenance.exs ./priv/repo/migrations/
RUN mix deps.compile open_mes_ext_demo --force && mix compile && mix phx.routes > /tmp/routes && \
    grep -F '/lab/orders' /tmp/routes && grep -F '/lab/maintenance' /tmp/routes
COPY open_mes/config/runtime.exs ./config/
RUN mix release
# Keep executable code, dynamic symbols and all BEAM modules. Remove the
# toolchain's native debugging sections before copying the release.
RUN cd _build/prod/rel/open_mes && \
    find erts-*/bin lib/*/priv/lib* -type f -exec sh -ec ' \
      for f do if readelf -h "$f" >/dev/null 2>&1; then strip --strip-debug "$f"; fi; done \
    ' sh {} +

# Match the builder's Debian generation for ERTS, OpenSSL and native libraries.
FROM debian:trixie-slim AS runtime
RUN --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl libncurses6 libstdc++6 openssl
# Discover dependencies on the target architecture, including native Erlang
# drivers. Fail the build on a missing library. Preserve Debian notices,
# trust roots, UTF-8, DNS and timezone support in the final filesystem.
RUN --mount=type=bind,from=builder,source=/work/open_mes/_build/prod/rel/open_mes,target=/release <<'EOF'
set -eu
mkdir -p /rootfs/usr/bin /rootfs/usr/lib /rootfs/tmp
chmod 1777 /rootfs/tmp
ln -s usr/bin /rootfs/bin
ln -s usr/lib /rootfs/lib
for tool in sh awk basename cat cut date dd dirname grep mkdir od readlink sed \
            curl openssl env hostname id ls sleep tr uname; do
    cp -L "/usr/bin/$tool" /rootfs/usr/bin/
done
for file in /rootfs/usr/bin/* /release/erts-*/bin/* /release/lib/*/priv/lib*/*.so; do
    if [ "$(head -c 4 "$file" | od -An -tx1 | tr -d ' ')" = "7f454c46" ]; then
        ldd "$file" >> /tmp/links
    fi
done
if grep 'not found' /tmp/links; then exit 1; fi
awk '$2 == "=>" && $3 ~ /^\// {print $3} $1 ~ /^\// {print $1}' /tmp/links | sort -u > /tmp/paths
while read -r lib; do
    cp -L --parents "$lib" /rootfs/
done < /tmp/paths
cp -a --parents /etc/passwd /etc/group /etc/nsswitch.conf /etc/os-release \
    /etc/ssl /usr/lib/os-release /usr/lib/ssl /usr/lib/locale /usr/lib/*/ossl-modules \
    /usr/lib/*/libnss_dns.so.2 /usr/lib/*/libnss_files.so.2 /usr/share/ca-certificates \
    /usr/share/zoneinfo /usr/share/terminfo /usr/share/doc /usr/share/common-licenses /rootfs/
ln -s /usr/share/zoneinfo/Etc/UTC /rootfs/etc/localtime
EOF

FROM scratch
COPY --from=runtime /rootfs/ /
WORKDIR /app
COPY --from=builder --chown=nobody:nogroup /work/open_mes/_build/prod/rel/open_mes ./
# Load modules on demand and keep the small local workload on two schedulers.
# The settings are defaults and can be overridden at runtime.
ENV LANG=C.UTF-8 RELEASE_MODE=interactive RELEASE_DISTRIBUTION=none POOL_SIZE=3 \
    ERL_FLAGS="+S 2:2 +SDcpu 1 +SDio 2 +sbwt none +sbwtdcpu none +sbwtdio none"
USER nobody
CMD ["sh", "-ec", "SECRET_KEY_BASE=$(openssl rand -hex 64); export SECRET_KEY_BASE; bin/open_mes eval 'OpenMes.Release.migrate()'; export PHX_SERVER=true; exec bin/open_mes start"]
