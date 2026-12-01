#!/usr/bin/env python3
"""GPRO Avito AI desktop window (pywebview)."""
import socket
import threading
import app

def choose_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]

def main():
    import webview
    app.conn().close()
    port = choose_port()
    server = app.ThreadingHTTPServer(('127.0.0.1', port), app.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        webview.create_window('GPRO Avito AI', f'http://127.0.0.1:{port}',
                              width=1250, height=820, min_size=(850,600), text_select=True)
        webview.start(gui='edgechromium', debug=False)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

if __name__ == '__main__':
    main()
