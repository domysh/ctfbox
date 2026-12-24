FROM python:3.6-slim

# Debian 11 is out of support and its packages are leaving the mirrors: use the
# snapshot this image was built from, which its sources.list carries commented out.
RUN sed -i -e '/^deb /d' -e 's/^# deb /deb /' /etc/apt/sources.list && \
    apt-get -o Acquire::Check-Valid-Until=false update && \
    apt-get install -y socat gcc g++ make libffi-dev libssl-dev
WORKDIR /service/
COPY ./requirements.txt ./requirements.txt
RUN pip install -r requirements.txt
ADD ./main.py ./main.py
RUN chmod +x main.py
ENTRYPOINT socat -d TCP-LISTEN:3000,reuseaddr,fork EXEC:'timeout -k 5 30 python3 -u main.py'