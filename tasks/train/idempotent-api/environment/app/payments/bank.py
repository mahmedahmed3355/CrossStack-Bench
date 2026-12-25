"""Moves the money: a client of the bank at BANK_URL."""

import http.client
import json
import os
import urllib.parse

TIMEOUT = 3.0


class BankError(Exception):
    """No answer that says what happened. The money may have been moved or not."""


def charge(reference: str, amount: int, currency: str) -> bool:
    """Charges a customer. False if the bank declines.

    The bank does a charge with the same reference only once and gives the same answer again.
    """
    url = urllib.parse.urlsplit(os.environ.get("BANK_URL", "http://127.0.0.1:9100"))
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=TIMEOUT)
    try:
        body = json.dumps({"reference": reference, "amount": amount, "currency": currency})
        connection.request("POST", "/charges", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        response.read()
    except (OSError, http.client.HTTPException) as error:
        raise BankError(repr(error)) from error
    finally:
        connection.close()
    if response.status == 200:
        return True
    if response.status == 402:
        return False
    raise BankError(f"the bank answered {response.status}")
