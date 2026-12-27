#
# Copyright (c) 2024, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

# pylint: disable=E0401 (import-error)

import logging
import time
from enum import Enum, unique
import datetime
import pprint

import random
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from feedgen.feed import FeedGenerator

from rssforward.utils import stringisoauto_to_date, escape_html, normalize_string
from rssforward.rssgenerator import RSSGenerator
from rssforward.rss.utils import init_feed_gen, dumps_feed_gen, add_data_to_feed
from rssforward.source.utils.react import extract_data_dict, get_nested_dict
from rssforward.source.utils.htmlbuild import convert_line, convert_list, convert_title, convert_content
from rssforward.source.utils.selenium import selenium_get_content
from typing import Any

_LOGGER = logging.getLogger(__name__)


MAIN_NAME = "pracuj.pl"
MAIN_URL = "https://www.pracuj.pl/"


@unique
class ParamsField(Enum):
    FILTER = "filter"
    LABEL = "label"
    URL = "url"
    ITEMSPERFETCH = "itemsperfetch"
    RECENTDAYS = "recentdays"
    OUTFILE = "outfile"


class PracujPlGenerator(RSSGenerator):
    def __init__(self, params_dict=None):
        super().__init__()
        self.params = {}
        if params_dict:
            self.params = params_dict.copy()
        self.filters_list = self.params.get(ParamsField.FILTER.value)

    def authenticate(self, _login, _password):
        return True

    def generate(self) -> dict[str, str]:
        _LOGGER.info("========== running %s scraper ==========", MAIN_NAME)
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


def get_offers_content(label, filter_url, filter_items, recent_days=777, *, throw=True):
    offers_links_list = get_offers_links(filter_url, filter_items, throw=throw)
    if not offers_links_list:
        return None

    feed_gen: FeedGenerator = init_feed_gen(MAIN_URL)
    feed_gen.title(label)
    feed_gen.description(label)

    for full_url in offers_links_list:
        to_continue = add_offer(feed_gen, label, full_url, recent_days)
        if not to_continue:
            break

    try:
        content = dumps_feed_gen(feed_gen)
    except ValueError:
        _LOGGER.error("unable to dump feed, content:\n%s", feed_gen)
        raise

    return content


def add_offer(feed_gen, label, offer_url, recent_days) -> bool:
    _LOGGER.info("getting offer details: %s", offer_url)
    data_dict = get_offer_info(offer_url)

    offer_id = data_dict["id"]
    offer_title = data_dict["title"]
    offer_company = data_dict["company"]
    # print(f"  {offer_company} {offer_title} {offer_published}")

    pub_date: datetime.datetime = data_dict["pub_date"]
    curr_time = datetime.datetime.now(tz=datetime.timezone.utc)
    time_diff = curr_time - pub_date
    diff_days = time_diff.total_seconds() / (60 * 60 * 24)
    if diff_days > recent_days:
        ## do not add older offers - on the site refreshed/renewed offers change its ID, so
        ## the offer will appear again in RSS with original publish date
        _LOGGER.warning("skipping offer - older than 7 days, publish date: %s", pub_date)
        return False

    item_desc = offer_to_html(data_dict)    # fill description

    ########

    feed_item = feed_gen.add_entry()

    # data_hash = calculate_dict_hash(data_dict)
    # calculating hash from data dict is to "fragile"
    # add date to prevent hash collision (very unlikely, but still...)
    feed_item.id(offer_id)

    feed_item.title(f"{label}: {offer_company} - {offer_title}")
    feed_item.author( {"name": MAIN_NAME, "email": MAIN_NAME} )
    feed_item.content(item_desc)
    feed_item.pubDate(pub_date)                        # fill publish date
    feed_item.link(href=offer_url, rel="alternate")
    # feed_item.link( href=desc_url, rel='via')        # does not work in thunderbird
    
    return True


def offer_to_html(data_dict: dict[str, str]) -> str:
    offer_id = data_dict["id"]
    offer_contract = data_dict["contract_type"]
    work_schedule = data_dict["work_schedule"]
    work_mode = data_dict["work_mode"]
    
    # fill description
    desc_sections = data_dict["sections"]

    offer_desc = ""
    offer_desc += f"""<div style="margin-left: 12px">{offer_contract}{work_schedule}{work_mode}</div>\n"""

    for sec_item in desc_sections:
        sec_content = convert_to_section(sec_item)
        offer_desc += f"{sec_content}<br/>\n"

    item_desc = offer_desc
    item_desc = normalize_string(item_desc)
    # item_desc = convert_to_html(item_desc)

    data_string = pprint.pformat(data_dict)
    data_string = escape_html(data_string)

    item_desc = f"""\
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


def sleep_random(max_seconds):
    factor = 1000
    # ruff: noqa: S311
    rand_secs = random.randint(1, max_seconds * factor)  # nosec
    time.sleep(rand_secs / factor)


# ============================================================


def get_offers_links(filter_url, filter_items, *, throw=True):
    _LOGGER.info("accessing offers list: %s", filter_url)
    response_text: str = selenium_get_content(filter_url)
    if not response_text:
        if throw:
            message = f"unable to get content from url: {filter_url}"
            raise RuntimeError(message)
        return None
    soup = BeautifulSoup(response_text, "html.parser")

    offers_links_list = soup.select('a[data-test*="link-offer"]')

    full_list = []
    for offer_item in offers_links_list:
        offer_url = offer_item["href"]
        full_url = urljoin(filter_url, offer_url)
        if full_url in full_list:
            continue
        full_list.append(full_url)

    items_num = min(filter_items, len(full_list))
    offers_links_tags = full_list[0:items_num]

    return offers_links_tags


def get_offer_info(offer_url=None, content: str = None) -> dict[str, Any]:
    # sleep_random(3)
    if offer_url:
        _LOGGER.info("extracting offer data: %s", offer_url)
        content = selenium_get_content(offer_url)
        if not content:
            _LOGGER.warning("unable to get job offer content")
            return None
    soup = BeautifulSoup(content, "html.parser")

    data_dict = extract_data_dict(soup)
    if data_dict is None:
        return None
    data_dict = get_nested_dict(data_dict, ["props", "pageProps"])

    # import pprint
    # pprint.pprint(data_dict)

    offer_id = data_dict["offerId"]

    queries_list = get_nested_dict(data_dict, ["dehydratedState", "queries"])
    if not queries_list:
        _LOGGER.warning("unable to get job data from url: %s", offer_url)
        return None
    query_data = queries_list[0]
    offer_data = get_nested_dict(query_data, ["state", "data"])
    offer_published = offer_data["publicationDetails"]["lastPublishedUtc"]

    attributes = offer_data["attributes"]

    offer_title = attributes["jobTitle"]
    offer_company = attributes["displayEmployerName"]

    employment = attributes["employment"]
    # full_remote = employment["entirelyRemoteWork"]
    work_schedule = convert_work_schedule(employment["workSchedules"])
    contract_types = convert_contract_data(employment["typesOfContracts"])
    work_mode = convert_work_mode(employment["workModes"])

    desc_sections = offer_data["sections"]

    ########

    # fill publish date
    item_date = stringisoauto_to_date(offer_published)

    return {
        "id": offer_id,
        "title": offer_title,
        "pub_date": item_date,
        "link": offer_url,
        "company": offer_company,
        "contract_type": contract_types,
        "work_schedule": work_schedule,
        "work_mode": work_mode,
        "sections": desc_sections,
    }


def convert_work_schedule(work_schedule_list):
    content_list = [item["name"] for item in work_schedule_list]
    if not content_list:
        return ""
    output = convert_list("Wymiar godzin:", content_list)
    return f"""{output}<br/>\n"""


def convert_contract_data(contract_data_list):
    content_list = []
    for item in contract_data_list:
        item_content = item["name"]
        salary = item["salary"]
        if salary:
            item_content += f""" {salary["from"]} - {salary["to"]}"""
            item_content += f""" {salary["currency"]["code"]} {salary["timeUnit"]["shortForm"]["name"]}"""
            item_content += f""" {salary["salaryKind"]["name"]}"""
        content_list.append(item_content)
    if not content_list:
        return ""
    output = convert_list("Rodzaj umowy:", content_list)
    return f"""{output}<br/>\n"""


def convert_work_mode(work_mode_list):
    content_list = [item["name"] for item in work_mode_list]
    if not content_list:
        return ""
    output = convert_list("Tryb pracy:", content_list)
    return f"""{output}<br/>\n"""


def convert_to_section(section_data):
    title = section_data.get("title")
    if title is None:
        return ""

    sub_sec_list = []

    model = section_data.get("model")
    if model is not None:
        model_content = convert_model(model)
        if model_content:
            sub_sec_list.append(model_content)

    sub_sections = section_data.get("subSections")
    if sub_sections is not None:
        for subsect in sub_sections:
            sub_content = convert_to_section(subsect)
            if sub_content:
                sub_sec_list.append(sub_content)

    if not sub_sec_list:
        return ""

    section_content = "<br/>\n".join(sub_sec_list)

    ret_content = ""
    if title:
        ret_content += """<!-- convert_to_section --><div style="margin-left: 12px">"""
        ret_content += convert_title(title)
        ret_content += section_content
        ret_content += "</div>\n"
    else:
        ret_content += f"{section_content}\n"
    return ret_content


def convert_model(model_data):
    title = None
    model_type = model_data["modelType"]

    if model_type == "open-dictionary":
        # section_name = model_data["dictionaryName"]
        items_list = []
        section_data = model_data["customItems"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        section_data = model_data["items"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        return convert_line(title, items_list, inline=True)

    if model_type == "open-dictionary-with-icons":
        # section_name = model_data["dictionaryName"]
        items_list = []
        section_data = model_data["customItems"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        section_data = model_data["items"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        return convert_list(title, items_list)

    if model_type == "bullets":
        section_data = model_data["bullets"]
        return convert_list(title, section_data)

    if model_type == "percentages":
        section_data = model_data["parts"]
        items_list = [f"""{item_dict["percent"]}% {item_dict["text"]}""" for item_dict in section_data]
        return convert_list(title, items_list)

    if model_type == "multi-paragraph":
        section_data = model_data["paragraphs"]
        return convert_content(title, section_data)

    if model_type == "gallery":
        # ignore
        return ""

    return f"<div>unhandled model type: {model_type}<br/>{model_data}</div>\n"


# ============================================================


def get_generator(gen_params=None) -> RSSGenerator:
    return PracujPlGenerator(gen_params)
