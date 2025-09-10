import re
import json
from bs4 import BeautifulSoup
from requests import Session
from requests.compat import quote, urljoin

from ..config import get_config
from ..localization import get_language
from ..error_helper import *
from .base import ApiPart, Supplier
from .scrape import scrape

BASE_URL = "https://www.laskakit.cz/"
SEARCH_URL = f"{BASE_URL}vyhledavani?string={{}}"
SUPPORTED_CURRENCIES = ('CZK', 'EUR', 'USD')
DPH = 1.21


class Laskakit(Supplier):
    def setup(self, currency, language, location, scraping, max_results):
        if location.upper() not in ('CZ', 'CZE'):
            return self.load_error(f"unsupported location '{location}'")

        if get_language(language)["alpha_2"] not in ('cs'):
            return self.load_error(f"invalid language code '{language}'")

        if currency not in SUPPORTED_CURRENCIES:
            return self.load_error(
                f"unsupported currency {currency} "
                f"(supported: {SUPPORTED_CURRENCIES})"
            )
        self.currency = currency

        if not scraping:
            error(f"failed to load '{self.name}' module (scraping is disabled)")
            return False

        self.max_results = max_results

        return True

    def search(self, search_term: str):
        # search_term must be a laskakit SKU
        search_safe = quote(search_term, safe="")

        if not (result := scrape(SEARCH_URL.format(search_safe), setup_hook=self.setup_hook)):
            return [], 0

        search_soup = BeautifulSoup(result.content, "html.parser")

        api_parts = []
        search_results = search_soup.find_all("div", attrs={"data-micro": "product"})

        for result in search_results[:self.max_results]:
            sku_link = urljoin(BASE_URL, result.find("a", attrs={"data-micro": "url"})["href"])
            sku = result.find("span", attrs={"data-micro": "sku"}).text

            if not (product_page := scrape(sku_link, setup_hook=self.setup_hook)):
                continue

            product_page_soup = BeautifulSoup(product_page.content, "html.parser")
            api_part = self.get_api_part(product_page_soup, sku, sku_link)

            if len(search_results) > 1 and search_term.lower() not in api_part.sku.lower():
                continue

            api_parts.append(api_part)

        exact_matches = [
            api_part for api_part in api_parts
            if api_part.SKU.lower() == search_term.lower()
            or api_part.MPN.lower() == search_term.lower()
        ]
        if len(exact_matches) == 1:
            return [exact_matches[0]], 1

        n_results = len(search_results)
        return api_parts, n_results if n_results > self.max_results else len(api_parts)

    def get_api_part(self, soup, sku: str, link: str) -> ApiPart | None:
        sku = sku.upper()
        shoptet_json_script = soup.find("script", text=re.compile(r"dataLayer\.push\(\{'shoptet'"))
        if not shoptet_json_script:
            error("failed to extract shoptet json")
            return None

        shoptet_json = shoptet_json_script.text
        s = "dataLayer.push("
        shoptet_json = shoptet_json[shoptet_json.find(s)+len(s):shoptet_json.find("}});")+2]
        # it is not acutally json, but rather a Javascript object definition
        shoptet_json = shoptet_json.replace("'shoptet'", '"shoptet"')
        shoptet = json.loads(shoptet_json)
        #info(f"shoptet object: {shoptet}")

        product = shoptet["shoptet"]["product"]

        assert product["code"] == sku

        manufacturer: str = product["manufacturer"]
        if manufacturer in ("LaskaKit_cz"):
            manufacturer = "Laskakit"

        category_path = product["defaultCategory"].split(" | ")

        image_url = soup.find(class_="p-main-image")["href"].split("?")[0]

        price_breaks = {}
        price_breaks[1] = float(product["priceWithVat"]) / DPH  # without VAT

        quantity_available = 0
        for i in product["codes"]:
            if i["code"] == product["code"]:
                quantity_available = float(i["quantity"])

        # if you want better (manually entered) part names, write a custom hook
        mpn = product["name"]

        api_part = ApiPart(
            description=product["name"],
            image_url=image_url,
            datasheet_url=None,  # TODO
            supplier_link=link,
            SKU=sku,
            manufacturer=manufacturer,
            manufacturer_link="",
            MPN=mpn,
            quantity_available=quantity_available,
            packaging="",
            category_path=category_path,
            parameters=None,
            price_breaks=price_breaks,
            currency=product["currency"],
        )
        #info(api_part)
        return api_part

    def setup_hook(self, session: Session):
        request_timeout = get_config()["request_timeout"]

        result = session.get(
            f"{BASE_URL}action/Currency/changeCurrency",
            params={"currencyCode": self.currency},
            timeout=request_timeout
        )

        if result.status_code == 200:
            return

        warning("failed to set Laskakit currency")
