FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core libusb-1.0-0 && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir 'qrcode[pil]==8.2' 'cryptography>=44,<49' 'paho-mqtt==2.1.0' 'zxing-cpp==3.2.2' 'ptouch==1.1.0' 'pyusb==1.3.1'
RUN python -c 'import usb.core; import ptouch' && ptouch --help >/dev/null
WORKDIR /app
COPY requests_center.py scanner-zxing.js scanner-zxing.LICENSE inventory_upgrade.py thumbnails.py network.py entities.py family.py family.html family.js family-signin.js sw.js manifest.webmanifest icon.svg server.py index.html migration.py drive_reports.py hd_label.py sync_server.py sync_client.py workspace_bridge.py /app/
ENV PYTHONUNBUFFERED=1
EXPOSE 8099 8443
CMD ["python", "/app/server.py"]
