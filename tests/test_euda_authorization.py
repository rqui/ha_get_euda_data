import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlparse

from test_eudaconnection_merge import _load_package


class EudaAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    def test_api_callbacks_and_referers_use_current_portal(self):
        module = _load_package()
        portal_host = "eu-data-act.vwgroup-datahub.com"

        self.assertEqual(urlparse(module.EUDA_BASE_URL).hostname, portal_host)
        for brand, client in module.EUDA_CLIENT_LIST.items():
            with self.subTest(brand=brand):
                self.assertEqual(
                    urlparse(client["REDIRECT_URL"]).hostname, portal_host
                )
        for headers in (module.EUDA_HEADERS_AUTH, module.EUDA_HEADERS_SESSION):
            self.assertEqual(urlparse(headers["Referer"]).hostname, portal_host)

    async def test_login_releases_lock_after_authentication_error(self):
        module = _load_package()
        connection = module.EUDAConnection.__new__(module.EUDAConnection)
        connection._LOGGER = Mock()
        discovery = AsyncMock(
            side_effect=[
                module.PyCupraAuthenticationException("test"),
                SimpleNamespace(status=503, url=module.AUTH_OIDCONFIG),
            ]
        )
        connection._session = SimpleNamespace(get=discovery)

        with self.assertRaises(module.PyCupraAuthenticationException):
            await connection._authorize()
        self.assertFalse(await asyncio.wait_for(connection._authorize(), timeout=1))
        self.assertEqual(discovery.await_count, 2)
