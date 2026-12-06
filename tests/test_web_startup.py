import errno
import json
import socket
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import tide.web.server as server

class WebStartupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch=patch.object(server,'RECOMMENDATIONS',SimpleNamespace(directory=Path(self.tmp.name)))
        self.patch.start();self.addCleanup(self.patch.stop)

    def running(self):
        http,port=server.bind_server(0,auto_port=True)
        thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        def close():http.shutdown();http.server_close();thread.join()
        self.addCleanup(close)
        return port

    def test_default_occupied_falls_back_but_explicit_port_does_not(self):
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1',0));occupied.listen()
            port=occupied.getsockname()[1]
            with patch.object(server,'matching_instance',return_value=False):
                http,actual=server.bind_server(port,auto_port=True)
            self.addCleanup(http.server_close)
            self.assertNotEqual(actual,port)
            with self.assertRaises(OSError) as error:server.bind_server(port)
            self.assertEqual(error.exception.errno,errno.EADDRINUSE)

    def test_repeat_launch_reuses_recorded_instance_and_does_not_close_it(self):
        port=self.running()
        self.assertTrue(server.matching_instance(port))
        with patch('webbrowser.open') as browser, patch('tide.web.server.background') as background:
            server.serve(open_browser=True,auto_port=True)
        browser.assert_called_once_with(f'http://127.0.0.1:{port}/#discover')
        background.assert_not_called()
        self.assertTrue(server.matching_instance(port))

    def test_wrong_data_identity_is_not_reused(self):
        expected=server.instance_identity()
        with patch('tide.web.server.HTTPConnection') as connect:
            response=connect.return_value.getresponse.return_value
            response.status=200;response.read.return_value=json.dumps({**expected,'dataId':'other'}).encode()
            self.assertFalse(server.matching_instance(4187))
        self.assertFalse(server.matching_instance(None))

    def test_dashboard_subpage_routes_assets_and_old_link(self):
        port=self.running()
        for path in ('/dashboard','/dashboard/','/dashboard.html'):
            connection=HTTPConnection('127.0.0.1',port)
            connection.request('GET',path);response=connection.getresponse();body=response.read().decode();connection.close()
            self.assertEqual(response.status,200)
            self.assertIn('href="/#discover"',body)
            self.assertIn('src="/i18n.js"',body)
