"""Klien API ProdSeller (https://prodseller.com/api-docs/).

Base https://prodseller.com/v1, auth header X-API-Key.
Order memakai Idempotency-Key stabil per checkout (invoice web)
agar retry tidak menagih saldo dua kali.
API key hanya dibaca dari config STB, tidak pernah dilog/ditampilkan.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

BASE_URL = "https://prodseller.com/v1"


class ProdSellerError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class ProdSeller:
    def __init__(self, api_key, base_url=BASE_URL, timeout=20):
        self.api_key = (api_key or "").strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    @property
    def configured(self):
        return bool(self.api_key)

    def _request(self, method, path, body=None, idempotency_key=None):
        if not self.configured:
            raise ProdSellerError(0, "API key ProdSeller belum diisi "
                                     "(excmenu > Web Toko > Configuration).")
        headers = {"X-API-Key": self.api_key,
                   "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)[:100]
        req = urllib.request.Request(self.base_url + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read().decode() or "{}")
            except Exception:
                payload = {}
            raise ProdSellerError(e.code,
                                  payload.get("error") or f"HTTP {e.code}")
        except Exception as e:  # jaringan/DNS/timeout
            raise ProdSellerError(0, f"Gagal menghubungi ProdSeller: {e}")

    def balance(self):
        """{'balance': float USDT, 'membership': str, ...}"""
        return self._request("GET", "/balance")

    def products(self):
        return self._request("GET", "/products").get("products", [])

    def product(self, product_id):
        return self._request("GET", f"/products/{product_id}")

    def orders(self, page=1, limit=20, status=None):
        q = f"?page={page}&limit={limit}"
        if status:
            q += f"&status={status}"
        return self._request("GET", "/orders" + q)

    def order(self, order_id):
        return self._request("GET", f"/orders/{order_id}")

    def create_order(self, product_id, quantity=1, email=None,
                     idempotency_key=None):
        body = {"productId": product_id, "quantity": quantity}
        if email:
            body["email"] = email
        return self._request("POST", "/orders", body=body,
                             idempotency_key=idempotency_key)
