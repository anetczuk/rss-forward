#
# Copyright (c) 2025, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

# pylint: disable=E0401 (import-error)

import logging
import time
import datetime as dt

import random
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from feedgen.feed import FeedGenerator

from selenium.webdriver.common.by import By
from selenium.webdriver.support.wait import WebDriverWait
from selenium.webdriver.support import expected_conditions

from rssforward.utils import normalize_string, write_data
from rssforward.rssgenerator import RSSGenerator
from rssforward.rss.utils import init_feed_gen, dumps_feed_gen, add_data_to_feed
from rssforward.source.utils.htmlbuild import convert_line, convert_list, convert_title, convert_content
from rssforward.source.utils.datacache import DataCache
from rssforward.source.utils.selenium import init_selenium_driver

_LOGGER = logging.getLogger(__name__)


MAIN_NAME = "UM Ursynów"
MAIN_URL = "https://ursynow.um.warszawa.pl"


class UMUrsynowGenerator(RSSGenerator):
    def __init__(self):
        super().__init__()

        # implementation of simple cache
        self.visited_items_urls: DataCache = DataCache()

    def authenticate(self, _login, _password):
        return True

    def generate(self) -> dict[str, str]:
        _LOGGER.info("========== running %s scraper ==========", MAIN_NAME)
        content = self.get_content()
        return {"news.xml": content}

    def get_content(self, items_num=20, html_output=None):
        news_links = get_news_links(items_num, _throw=False)
        if not news_links:
            return None

        feed_gen: FeedGenerator = init_feed_gen(MAIN_URL)
        feed_gen.title(MAIN_NAME)
        feed_gen.description(MAIN_NAME)

        for full_url in news_links:
            self.add_news(feed_gen, full_url, html_output)

        try:
            content = dumps_feed_gen(feed_gen)
        except ValueError:
            _LOGGER.error("unable to dump feed, content:\n%s", feed_gen)
            raise

        return content

    def add_news(self, feed_gen, item_url, html_output=None):
        data_dict = self.visited_items_urls.get(item_url)
        if data_dict:
            _LOGGER.info("using item cache for: %s", item_url)
        else:
            data_dict = extract_news_data(item_url)
            self.visited_items_urls[item_url] = data_dict

        if not data_dict:
            return

        if html_output:
            _LOGGER.info("writing html content to file: %s", html_output)
            content = data_dict["content"]
            write_data(html_output, content)
        add_data_to_feed(feed_gen, data_dict)


def get_news_links(posts_num=9999, *, _throw=True):
    url = "https://ursynow.um.warszawa.pl/kalendarz?delta=75"
    _LOGGER.info("accessing news list: %s", url)
    with init_selenium_driver(headless=True) as driver:
        driver.get(url)

        WebDriverWait(driver, 10).until(
            expected_conditions.visibility_of_element_located((By.CSS_SELECTOR, "div.events-search-results")),
        )

        content = driver.page_source

        soup = BeautifulSoup(content, "html.parser")
        full_list = []
        articles_list = soup.find_all("li", attrs={"class": "search-results__item"})
        _LOGGER.info("got articles: %s", len(articles_list))
        for article in articles_list:
            article_header = article.find_all("h2", attrs={"class": "search-results__title"})[0]
            link = article_header.select("a")[0]
            item_url = link.get("href")
            if not item_url:
                continue
            full_url = urljoin(MAIN_URL, item_url)
            full_list.append(full_url)

        items_num = min(posts_num, len(full_list))
        return full_list[0:items_num]


def extract_news_data(news_url):
    # sleep_random(3)

    _LOGGER.info("getting offer details: %s", news_url)

    with init_selenium_driver(headless=True) as driver:
        driver.get(news_url)

        WebDriverWait(driver, 10).until(
            expected_conditions.visibility_of_element_located((By.CSS_SELECTOR, "div.asset-full-content")),
        )

        content = driver.page_source

    soup = BeautifulSoup(content, "html.parser")

    id_value = news_url.rsplit("/", 1)[-1]

    ## usually id 'div', at least once happened to be 'article'
    articles_list = soup.find_all(["div", "article"], attrs={"id": "column-2"})
    if not articles_list:
        _LOGGER.warning("unable to get article from: %s", news_url)
        return None

    article = articles_list[0]
    article_title_list = article.find_all("h1", attrs={"class": "article-title"})
    if not article_title_list:
        _LOGGER.warning("unable to get event from: %s", news_url)
        return None
    title_text = article_title_list[0].text

    article_element_list = article.find_all("button")
    for item in article_element_list:
        item.clear()

    article_element = article.find_all("span", attrs={"class": "header-back-to"})[0]
    article_element.clear()

    article_element = article.find_all("div", attrs={"class": "article-tools"})[0]
    article_element.clear()

    item_desc = str(article)
    item_desc = normalize_string(item_desc)
    # item_desc = convert_to_html(item_desc)

    utc_dt = dt.datetime.now(dt.timezone.utc)
    item_date = utc_dt.astimezone()

    content = f"""\
<style>
.highlighted-image {{
    max-width: 300px;
    max-height: 300px;
}}
</style>

{item_desc}
"""

    return {
        "id": id_value,
        "title": title_text,
        "author": {"name": MAIN_NAME, "email": MAIN_NAME},
        "content": content,
        "pub_date": item_date,
        "link": news_url,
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


def sleep_random(max_seconds):
    # ruff: noqa: S311
    rand_secs = random.randint(1, max_seconds)  # nosec
    time.sleep(rand_secs)


# ============================================================


def get_generator(_gen_params=None) -> RSSGenerator:
    return UMUrsynowGenerator()
