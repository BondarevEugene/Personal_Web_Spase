"""OmniFactory receives only the aggregate sales contract, never a customer record."""
import json

import httpx
import pytest

from portal import managed_web as web

READ="numerology-read-"+"r"*40
WRITE="numerology-write-"+"w"*40
BASE={"version":"1","product":"portrait_pdf","currency":"UAH","mode":"pilot","price_minor":0,"revision":0,"ready":False,"counts":dict.fromkeys(web.COMMERCE_STATES,0),"collected_minor":0}


def test_sales_api_uses_separate_tokens_and_exact_contract(monkeypatch):
    monkeypatch.setenv(web.NUMEROLOGY_READ_TOKEN_ENV,READ)
    monkeypatch.setenv(web.NUMEROLOGY_WRITE_TOKEN_ENV,WRITE)
    original=httpx.Client
    sent=[]
    response=BASE.copy()

    def send(req):
        sent.append((req.method,str(req.url),req.headers["authorization"]))
        if req.method=="POST":
            assert json.loads(req.content)=={"mode":"paused","price_minor":19900,"revision":0,"confirm":True}
        return httpx.Response(200,json=response)

    monkeypatch.setattr(web.httpx,"Client",lambda **kw:original(transport=httpx.MockTransport(send),**kw))
    assert web.numerology_call("GET","commerce")==BASE
    response.update(mode="paused",price_minor=19900,revision=1)
    body={"mode":"paused","price_minor":19900,"revision":0,"confirm":True}
    assert web.numerology_call("POST","commerce",body)["revision"]==1
    assert sent==[("GET",web.NUMEROLOGY_ORIGIN+"/api/ops/v1/commerce","Bearer "+READ),
                   ("POST",web.NUMEROLOGY_ORIGIN+"/api/ops/v1/commerce","Bearer "+WRITE)]
    with pytest.raises(web.ManagementError):
        web.numerology_call("POST","commerce",{**body,"confirm":False})
    response["customer_data"]={"birth":"2000-01-01"}
    with pytest.raises(web.ManagementError):
        web.numerology_call("GET","commerce")
    response.pop("customer_data")
    response["counts"]={"foreign":1}
    with pytest.raises(web.ManagementError):
        web.numerology_call("GET","commerce")
    monkeypatch.delenv(web.NUMEROLOGY_WRITE_TOKEN_ENV)
    with pytest.raises(web.ManagementError):
        web.numerology_call("POST","commerce",body)
