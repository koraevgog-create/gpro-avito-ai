#!/usr/bin/env python3
"""Windows desktop wrapper for GPRO Avito AI 0.3."""
import socket
import threading
import sys
import os

# Support PyInstaller and local source execution.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "GPRO_Avito_AI_MVP"))

import studio

def choose_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def main():
    import webview
    studio.ready()
    port = choose_port()
    server = studio.ThreadingHTTPServer(("127.0.0.1", port), studio.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        webview.create_window(
            "GPRO Avito AI 0.3",
            f"http://127.0.0.1:{port}",
            width=1380,
            height=880,
            min_size=(960, 650),
            text_select=True,
        )
        webview.start(gui="edgechromium", debug=False)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

if __name__ == "__main__":
    main()
