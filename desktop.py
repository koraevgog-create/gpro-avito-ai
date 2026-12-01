#!/usr/bin/env python3
"""Windows desktop wrapper for GPRO Avito AI 0.5 — locally served PyWebView."""
import socket
import threading
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "GPRO_Avito_AI_MVP"))
import nextgen

def choose_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def main():
    import webview
    nextgen.ready()
    port=choose_port()
    server=nextgen.studio.ThreadingHTTPServer(("127.0.0.1",port),nextgen.Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True,name="GPROHttp")
    thread.start()
    try:
        webview.create_window(
            "GPRO Avito AI 0.5",
            f"http://127.0.0.1:{port}",
            width=1440,
            height=900,
            min_size=(960,650),
            text_select=True,
        )
        webview.start(gui="edgechromium",debug=False)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

if __name__=="__main__":
    main()
