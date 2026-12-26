#
# Copyright (c) 2024, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

# pylint: disable=E0401 (import-error)

import logging
from enum import Enum, unique
import datetime

import pprint
import json
import requests
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from rssforward.utils import convert_to_html, stringiso_to_date, escape_html, normalize_string
from rssforward.rssgenerator import RSSGenerator
from rssforward.rss.utils import init_feed_gen, dumps_feed_gen

_LOGGER = logging.getLogger(__name__)


MAIN_URL = "https://justjoin.it/"


HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/116.0",
    "Version": "2",
}


@unique
class ParamsField(Enum):
    FILTER = "filter"
    LABEL = "label"
    URL = "url"
    ITEMSPERFETCH = "itemsperfetch"
    RECENTDAYS = "recentdays"
    OUTFILE = "outfile"


class JustJoinItGenerator(RSSGenerator):
    def __init__(self, params_dict=None):
        super().__init__()
        self.params = {}
        if params_dict:
            self.params = params_dict.copy()

        self.filters_list = self.params.get(ParamsField.FILTER.value)

    def authenticate(self, _login, _password):
        return True

    def generate(self) -> dict[str, str]:
        _LOGGER.info("========== running justjoinit scraper ==========")
        if self.filters_list is None:
            _LOGGER.info("nothing to get - no filters")
            return {}
        ret_dict = {}
        for filter_data in self.filters_list:
            filter_label = filter_data.get(ParamsField.LABEL.value)
            filter_url = filter_data.get(ParamsField.URL.value)
            filter_items = filter_data.get(ParamsField.ITEMSPERFETCH.value, 20)
            filter_days = filter_data.get(ParamsField.RECENTDAYS.value, 777)
            _LOGGER.info("accessing: %s with filter %s", filter_label, filter_url)
            outfile = filter_data.get(ParamsField.OUTFILE.value)
            content = get_offers_content(filter_label, filter_url, filter_items, filter_days)
            ret_dict[outfile] = content
        return ret_dict


# ============================================================


def get_offers_content(label, main_url, items_num_to_fetch, recent_days=777, attempts=3, *, throw=True):
    json_offers_list = get_offers_links(main_url, items_num_to_fetch, throw=throw)

    feed_gen = init_feed_gen(MAIN_URL)
    feed_gen.title(label)
    feed_gen.description(label)

    _LOGGER.info("found %s items", len(json_offers_list))
    for offer in json_offers_list:
        to_continue = add_offer(feed_gen, label, offer, recent_days, _attempts=attempts)
        if not to_continue:
            break

    return dumps_feed_gen(feed_gen)


def add_offer(feed_gen, label, offer_url, recent_days, _attempts=3) -> bool:
    _LOGGER.info("getting offer details: %s", offer_url)
    data_dict = get_offer_info(offer_url)

    offer_id = data_dict["id"]
    offer_title = data_dict["title"]
    offer_company = data_dict["company"]
    offer_published = data_dict["date_posted"]
    # print(f"  {offer_company} {offer_title} {offer_published}")

    # required_skills = data_dict.get("requiredSkills")
    # if isinstance(required_skills, list):
    #     data_dict["requiredSkills"] = sorted(required_skills)

    item_date = stringiso_to_date(offer_published)

    curr_time = datetime.datetime.now(tz=datetime.timezone.utc)
    time_diff = curr_time - item_date
    diff_days = time_diff.total_seconds() / (60 * 60 * 24)
    if diff_days > recent_days:
        ## do not add older offers - on the site refreshed/renewed offers change its ID, so
        ## the offer will appear again in RSS with original publish date
        _LOGGER.warning("skipping offer - older than 7 days, publish date: %s", offer_published)
        return False

    item_desc = offer_to_html(data_dict)    # fill description

    ########

    feed_item = feed_gen.add_entry()

    # data_hash = calculate_dict_hash(data_dict)
    # calculating hash from data dict is to "fragile"
    # add date to prevent hash collision (very unlikely, but still...)
    feed_item.id(offer_id)

    feed_item.title(f"{label}: {offer_company} - {offer_title}")
    feed_item.author({"name": "justjoin.it", "email": "justjoin.it"})
    feed_item.content(item_desc)
    feed_item.pubDate(item_date)                        # fill publish date
    feed_item.link(href=offer_url, rel="alternate")
    # feed_item.link( href=desc_url, rel='via')        # does not work in thunderbird
    
    return True


def offer_to_html(data_dict: dict[str, str]) -> str:
    offer_id = data_dict["id"]
    offer_desc = data_dict["description"]
    offer_salary = data_dict["salary"]

    item_desc = offer_desc
    item_desc = normalize_string(item_desc)
    item_desc = convert_to_html(item_desc)

    data_string = pprint.pformat(data_dict)
    data_string = escape_html(data_string)

    if offer_salary:
        item_desc = f"""\
<b>Salary:</b> {offer_salary}

<br/>

{item_desc}
"""

    item_desc = f"""\
<style>
#deckgl-wrapper,
#offerCardCompanyLogo,
.slick-slider,
button,
svg {{
    display: none;
}}
.MuiBox-root > ul > li {{
    display: none;
}}
</style>

{item_desc}

<br/>

<div>
ID: {offer_id}<br/>
Data:<br/>
<pre>
{data_string}
</pre>
</div>
"""
    return item_desc


# ============================================================


def get_offers_links(main_url, items_num_to_fetch, *, throw=True):
    response = requests.get(main_url, headers=HEADERS, timeout=20)
    response.raise_for_status()
    
    soup = BeautifulSoup(response.text, "html.parser")
    
    offers = []
    
    for link in soup.select("a.offer-card[href]"):
        href = link["href"]
        offers.append(urljoin(main_url, href))

    items_num = min(items_num_to_fetch, len(offers))
    json_offers_list = offers[0:items_num]
    return json_offers_list


def get_offer_info(offer_link) -> dict[str, str]:
    response = requests.get(
        offer_link,
        headers=HEADERS,
        timeout=20
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    offer_slug = urlparse(offer_link).path.rstrip("/").split("/")[-1]

    result = {
        "id": "",
        "url": offer_link,
        "title": "",
        "company": "",
        "location": "",
        "salary": "",
        "experience": "",
        "employment_type": "",
        "contract_type": "",
        "work_mode": "",
        "date_posted": "",
        "valid_through": "",
        "description": "",
    }

    # Extract JSON-LD structured data if available
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text())

            if isinstance(data, list):
                items = data
            else:
                items = data.get("@graph", [data])

            for item in items:
                if item.get("@type") != "JobPosting":
                    continue

                # import pprint
                # pprint.pprint(item)

                posted_date = item["datePosted"]
                result["id"] = f"{posted_date}_{offer_slug}"
                result["title"] = item["title"]
                result["company"] = item["hiringOrganization"]["name"]
                result["date_posted"] = posted_date
                result["valid_through"] = item["validThrough"]

                result["description"] = item["description"]

                location = item.get("jobLocation", {})
                if isinstance(location, list):
                    location = location[0] if location else {}

                address = location.get("address", {})
                result["location"] = (
                    address.get("addressLocality", "")
                )

        except (json.JSONDecodeError, AttributeError, TypeError):
            continue

    # Extract information from page text
    page_text = soup.get_text("\n", strip=True)
    lines = [line.strip() for line in page_text.splitlines() if line.strip()]
    
    labels = {
        "experience": "Experience",
        "employment_type": "Employment Type",
        "contract_type": "Contract type",
        "work_mode": "Work mode",
        "location": "Location",
    }
    
    for key, label in labels.items():
        for i, line in enumerate(lines):
            if line.lower() == label.lower() and i + 1 < len(lines):
                result[key] = lines[i + 1]
                break

    # Extract salary
    text = soup.get_text(" ", strip=True)
    result["salary"] = extract_salary(text)

    return result


def extract_salary(page_text: str) -> str | None:
    text = page_text.replace("\xa0", " ").replace("\u202f", " ")

    # Normalize whitespace but preserve logical separation.
    lines = [
        re.sub(r"\s+", " ", line).strip()
        for line in text.splitlines()
    ]

    text = "\n".join(line for line in lines if line)

    amount = r"\d[\d ]*(?:[,.]\d+)?"
    currency = r"(?:PLN|EUR|USD|GBP|CHF|CZK|SEK|NOK|DKK)"

    pattern = re.compile(
        rf"""
        (?P<amount>
            {amount}
            (?:\s*[-–—]\s*{amount})?
        )
        \s+
        (?P<currency>{currency})
        \s+
        (?P<period>
            (?:(?:Net|Gross)\s+)?
            per\s+(?:hour|month|year|day)
            (?:\s*[-–—]\s*(?:B2B|UoP))?
        )
        """,
        re.IGNORECASE | re.VERBOSE
    )

    # Prefer the dedicated salary section.
    salary_section = re.search(
        r"(?im)^\s*Salary\s*$([\s\S]{0,300})",
        text
    )

    search_text = salary_section.group(1) if salary_section else text

    match = pattern.search(search_text)

    if not match:
        return None

    return re.sub(
        r"\s+",
        " ",
        match.group(0)
    ).strip()


# ============================================================


def get_generator(gen_params=None) -> RSSGenerator:
    return JustJoinItGenerator(gen_params)
