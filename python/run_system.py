"""
SpectraSafe - Unified Runtime Launcher
======================================
Starts both the EMQX Cloud MQTT receiver (background thread when credentials
are configured) and the Flask live monitoring dashboard in one command.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from python.app import create_app
from python.config import load_config
from python.mqtt_receiver import SpectraSafeMQTTReceiver
from python.utils import configure_logging


logger = configure_logging("spectrasafe.runner")


def main() -> None:
    cfg = load_config()
    receiver: SpectraSafeMQTTReceiver | None = None
    rx_thread: threading.Thread | None = None

    if cfg.emqx_password and cfg.emqx_password != "CHANGE_ME" and cfg.emqx_ca_cert.exists():
        receiver = SpectraSafeMQTTReceiver(config=cfg)
        rx_thread = threading.Thread(
            target=receiver.start,
            kwargs={"blocking": True},
            name="spectrasafe-mqtt-receiver",
            daemon=True,
        )
        rx_thread.start()
        logger.info("Started background EMQX MQTT receiver thread")
        time.sleep(0.5)
    else:
        logger.warning(
            "EMQX_PASSWORD not set (or CA cert missing). Starting dashboard in read-only DB mode without live MQTT receiver."
        )

    app = create_app(config=cfg)
    try:
        logger.info("Starting SpectraSafe dashboard on http://%s:%s", cfg.flask_host, cfg.flask_port)
        app.run(host=cfg.flask_host, port=cfg.flask_port, debug=False, use_reloader=False)
    finally:
        if receiver is not None:
            receiver.stop()


if __name__ == "__main__":
    main()
