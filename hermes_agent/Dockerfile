FROM nousresearch/hermes-agent:v1.1.2

USER root

RUN apt-get -o Acquire::Retries=3 update && \
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --no-install-recommends nginx && \
    rm -rf /var/lib/apt/lists/* && \
    rm -f /etc/nginx/sites-enabled/default

RUN set -eu; \
    case "$(dpkg --print-architecture)" in \
        amd64) ttyd_arch="x86_64"; ttyd_sha="8a217c968aba172e0dbf3f34447218dc015bc4d5e59bf51db2f2cd12b7be4f55" ;; \
        arm64) ttyd_arch="aarch64"; ttyd_sha="b38acadd89d1d396a0f5649aa52c539edbad07f4bc7348b27b4f4b7219dd4165" ;; \
        *) echo "Unsupported architecture for Hermes CLI terminal" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 --retry-all-errors --connect-timeout 15 --max-time 120 \
        -o /usr/local/bin/ttyd \
        "https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.${ttyd_arch}"; \
    printf '%s  %s\n' "${ttyd_sha}" /usr/local/bin/ttyd | sha256sum -c -; \
    chmod 0755 /usr/local/bin/ttyd

COPY configure.py /usr/local/lib/ha-hermes/configure.py
COPY config_ui.py /usr/local/lib/ha-hermes/config_ui.py
COPY config_ui.html /usr/local/lib/ha-hermes/config_ui.html
COPY terminal.html /usr/local/lib/ha-hermes/terminal.html
COPY cli_launcher.py /usr/local/lib/ha-hermes/cli_launcher.py
COPY prepare_native_ha.py /usr/local/lib/ha-hermes/prepare_native_ha.py
COPY nginx.conf /etc/nginx/conf.d/hermes.conf
COPY ttyd-LICENSE /usr/share/doc/hermes-addon/ttyd-LICENSE
COPY entrypoint.sh /usr/local/bin/ha-hermes-entrypoint
COPY main_launcher.sh /usr/local/bin/ha-hermes-main
COPY s6-rc.d/ /etc/s6-overlay/s6-rc.d/
RUN chmod 0755 /usr/local/bin/ha-hermes-entrypoint
RUN chmod 0755 /usr/local/bin/ha-hermes-main
RUN chmod 0755 /etc/s6-overlay/s6-rc.d/hermes-addon-config-ui/run
RUN chmod 0755 /etc/s6-overlay/s6-rc.d/hermes-addon-cli/run
RUN chmod 0755 /etc/s6-overlay/s6-rc.d/hermes-addon-proxy/run

ENTRYPOINT ["/usr/local/bin/ha-hermes-entrypoint"]

CMD ["gateway", "run"]