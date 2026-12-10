import ipaddress
import os

bind = "0.0.0.0:8000"
workers = 1
threads = 2
timeout = 30
graceful_timeout = 20
errorlog = "-"
# Error logs only. Request URLs may contain user-controlled query parameters.
accesslog = None
worker_tmp_dir = "/tmp"
control_socket_disable = True

proxy_ips = [ip.strip() for ip in os.environ.get("DEALWATCH_TRUSTED_PROXY_IPS", "").split(",") if ip.strip()]
forwarded_allow_ips = ",".join(str(ipaddress.ip_address(ip)) for ip in proxy_ips)
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}
