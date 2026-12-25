FROM --platform=$BUILDPLATFORM docker.io/oven/bun AS frontend
WORKDIR /app
ADD ./frontend/package.json .
ADD ./frontend/bun.lock .
RUN bun install
COPY ./frontend/ .
RUN bun run build

FROM public.ecr.aws/docker/library/golang:1.24

WORKDIR /app/

RUN apt-get update && \
	apt-get install -y python3-pip python3-dev python3-capstone build-essential \
	iproute2 iputils-ping netcat-openbsd traceroute tcpdump ethtool iptables cmake \
	libcapstone-dev dnsutils

COPY ./checkers/requirements.txt /tmp/requirements.txt
RUN pip3 install --break-system-packages -r /tmp/requirements.txt

COPY ./entry.sh /tmp/
RUN chmod +x /tmp/entry.sh
WORKDIR /app/src/
COPY ./src/go.mod ./src/go.sum ./
RUN go mod download
COPY ./src/ .
RUN go build -o ctfserver .
COPY --from=frontend /app/dist ./frontend

ENTRYPOINT [ "/tmp/entry.sh" ]
