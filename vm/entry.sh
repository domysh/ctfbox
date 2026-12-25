#!/usr/bin/env bash

###################################################
# THIS IS NOT A CHALLENGE, IS THE SETUP OF THE VM #
###################################################

export COMPOSE_BAKE=true


if ! grep -q "# Extra Hosts DON'T REMOVE" /etc/hosts; then
    echo "# Extra Hosts DON'T REMOVE" >> /etc/hosts
    if [[ -f /etc/.extra_hosts ]]; then
        cat /etc/.extra_hosts >> /etc/hosts
    fi
fi

has_compose() {
    [[ -f "$1/compose.yml" || -f "$1/compose.yaml" || -f "$1/docker-compose.yml" || -f "$1/docker-compose.yaml" ]]
}

wait_docker() {
    until docker ps > /dev/null 2>&1; do
        sleep 1
    done
}

if [[ "$1" == "prebuild" ]]; then
    /usr/lib/systemd/systemd-binfmt
    dockerd > /var/log/dockerd.log 2>&1 &
    wait_docker
    for path in /root/*/; do
        has_compose "$path" || continue
        echo "Building $path"
        cd "$path" && docker compose build
        EXITCODE=$?
        echo "Build of $path exited with $EXITCODE"
        if [[ "$EXITCODE" != 0 ]]; then
            echo "Failed to build $path"
            exit $EXITCODE
        fi
    done
    echo "Prebuild execution done"
    exit 0
fi

if [[ "$1" == "entry" ]]; then
    wait_docker
    for path in /root/*/; do
        has_compose "$path" && cd "$path" || continue
        if [[ -f predeploy.sh ]]; then
            echo "Executing predeploy.sh"
            bash predeploy.sh
        fi
        docker compose up -d --build
    done

    tail -f /dev/null
fi

# Pre Deploy script can be useful to run some commands before the deployment of the services
# Eg.

# #!/usr/bin/bash
# cd $(dirname "$(readlink -f $0)")
# if [[ ! -f ".env" ]]; then
#     echo "SECRET_KEY=$(openssl rand -hex 32)" > .env
# fi

#To generate an .env file with a random SECRET_KEY different for each team