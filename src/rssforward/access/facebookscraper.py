#
# Copyright (c) 2024, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

# pylint: disable=E0401 (import-error)
# pylint: disable=C0103 (invalid-name)

import logging
import time
import datetime as dt
import locale
import pprint

from pathlib import Path

import threading
from contextlib import contextmanager

import selenium.common
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions
from selenium.webdriver.support.ui import WebDriverWait

from rssforward.utils import add_timezone, calculate_str_hash
from rssforward.source.utils.selenium import init_selenium_driver

_LOGGER = logging.getLogger(__name__)


lib_logger = logging.getLogger("selenium.webdriver")
lib_logger.setLevel(logging.WARNING)

lib_logger = logging.getLogger("urllib3.connectionpool")
lib_logger.setLevel(logging.WARNING)


MAIN_URL = "https://www.facebook.com"


class FacebookScraper:
    HEADLESS = True

    def __init__(self, headless=None):
        self.headless = headless
        if self.headless is None:
            self.headless = FacebookScraper.HEADLESS
        self.driver = self._init_driver()
        self.title = None

    def __enter__(self):
        """Enter context manager."""
        return self

    def __exit__(self, _exc_type, _exc_value, _exc_traceback):
        """Exit context manager."""
        self.close()

    def close(self):
        if self.headless:
            self.driver.quit()

    def get_title(self) -> str:
        return self.title

    ## returns: {"id": str, "title": str, "event_date": datetime, "place": str, "content": str,
    ##           "pub_date": datetime, "url": str }
    def get_page_items(self, page_id, items_number=None):
        _LOGGER.info("getting page data from: %s", page_id)
        items_list: list[dict[str, str]] = self.get_page_posts(page_id)

        # import pprint
        # pprint.pprint( items_list )

        if items_number is not None:
            items_num = min(items_number, len(items_list))
            items_list = items_list[0:items_num]

        items_data = []
        for item_dict in items_list:
            if item_dict["type"] == "post":
                ## https://www.facebook.com/{page_id}/posts/{post_id}?params
                post_link = item_dict["url"]
                if post_link is None:
                    _LOGGER.error("skipping post - could not get required data")
                    continue
                post_content = item_dict["content"]
                ## extracting post_id from post url is not reliable - facebook changes the value more or less once a day
                ## so we need to calculate hash from content
                post_id = calculate_str_hash(post_content)
                # post_id = extract_post_id_from_url(post_link)
                # if post_id is None:
                #     _LOGGER.error("skipping post - could not get required data")
                #     continue
                post_details = {}
                post_details.update(item_dict)
                post_details["id"] = post_id
                post_details["place"] = None
                items_data.append(post_details)

            elif item_dict["type"] == "event":
                event_link = item_dict["url"]
                event_details = self.get_event_details(event_link)
                if event_details:
                    event_details["pub_date"] = item_dict["pub_date"]
                    items_data.append(event_details)

            else:
                _LOGGER.warning("unknown item type: %s", item_dict["type"])
                pprint.pprint(item_dict)  # noqa: T203

        return items_data

    def get_page_posts(self, page_id) -> list[dict[str, str]]:
        for _attempt in range(3):
            article_list = self._open_get_articles(page_id)
            if article_list:
                break
            time.sleep(2)  ## wait before reload

        if not article_list:
            _LOGGER.error("could not get posts list")
            # curr_size = self.driver.get_window_size()
            # self.driver.set_window_size(curr_size["width"], curr_size["height"] * 2)
            self._take_screenshot(page_id)
            return []

        _LOGGER.debug("found article elements: %s", len(article_list))
        found_articles: list[dict[str, str]] = []
        for article in article_list:
            tag_pagelet = article.get_attribute("data-pagelet")
            if not tag_pagelet.startswith("TimelineFeedUnit"):
                _LOGGER.debug("skipping article tag: %s", tag_pagelet)
                continue
            ## single post
            _LOGGER.debug("found article tag: %s", tag_pagelet)

            raw_data = {
                "type": None,  # "post" or "event"
                "title": None,
                "url": None,
                "pub_date": None,
                "content": None,  # empty when event
                "event_date": None,  # empty when post
            }

            post_messages = article.find_elements(By.CSS_SELECTOR, "[data-ad-rendering-role='story_message']")
            if post_messages:
                ## regular post case
                post_item = post_messages[0]

                ## expand description
                see_more_expanded = self._expand_see_more(post_item)
                if see_more_expanded is False:
                    _LOGGER.warning("could not expand description")
                else:
                    _LOGGER.debug("'See more' expanded")

                post_href = None
                pub_date = None
                link_list = article.find_elements(By.CSS_SELECTOR, "a[role='link']")
                for item in link_list:
                    href = item.get_attribute("href")
                    if "posts" not in href:
                        continue
                    post_href = href
                    pub_date = pub_string_to_date(item.text)
                    break

                if not post_href:
                    _LOGGER.error("could not find post URL")
                    continue

                post_href = post_href.split("?")[0]
                _LOGGER.debug("found post: %s", post_href)
                post_content = post_item.text
                post_title = get_content_title(post_content, 40)
                post_title = f"{post_title}"

                ## post title
                ## post has no start date
                raw_data["type"] = "post"
                raw_data["title"] = post_title
                raw_data["url"] = post_href  ## link
                raw_data["pub_date"] = pub_date
                raw_data["content"] = post_content
                # raw_data["event_date"] = None     ## no event date
                found_articles.append(raw_data)
                continue

            ## event case
            link_list = article.find_elements(By.CSS_SELECTOR, "a[aria-label]")
            _LOGGER.debug("found article links: %s", len(link_list))
            pub_date = None
            for item in link_list:
                item_children = item.find_elements(By.XPATH, "*")
                if len(item_children) < 1:
                    pub_date = pub_string_to_date(item.text)
                    continue
                span_list = item.find_elements(By.TAG_NAME, "span")
                _LOGGER.debug("found link spans: %s", len(span_list))
                ## event case
                href = item.get_attribute("href")
                event_data = []
                for span in span_list:
                    children = span.find_elements(By.XPATH, "*")
                    if len(children) > 0:
                        continue
                    content = span.text
                    ## replace strange whitespaces (e.g. non-breaking space) with regular space
                    content = " ".join(content.split())
                    event_data.append(content)
                if event_data:
                    event_data.reverse()
                    href = href.split("?")[0]
                    _LOGGER.debug("found event: %s", href)
                    ## event has no content on main page
                    ## add: event_title, event_date, event_link, event_pub_date, None
                    raw_data["type"] = "event"
                    raw_data["title"] = event_data[0]
                    raw_data["url"] = href  ## link
                    raw_data["pub_date"] = pub_date
                    raw_data["event_date"] = event_data[1]
                    # raw_data["content"] = None        ## no content
                    found_articles.append(raw_data)
        return found_articles

    ## returns: {"id": str, "title": str, "date": datetime, "place": str, "content": str}
    def get_event_details(self, details_url):
        _LOGGER.info("scrapping event data from: %s", details_url)

        event_id = extract_event_id_from_url(details_url)
        if event_id is None:
            return None

        self.driver.get(details_url)

        self._accept_cookies()
        self._close_login_popup()
        self._hide_login_bar()

        time.sleep(1)  ## wait for 'See more' to be clickable

        ## main section
        main_section_list = self.driver.find_elements(By.CSS_SELECTOR, "[aria-label='Event Permalink']")
        _LOGGER.debug("found main sections: %s", len(main_section_list))
        if len(main_section_list) != 1:
            _LOGGER.warning("unable to get main section, got: %s", len(main_section_list))
            return None

        main_data_dict = {}
        main_section = main_section_list[0]

        ## expand description
        see_more_expanded = self._expand_see_more(main_section)
        if see_more_expanded is False:
            _LOGGER.warning("could not expand description")
        else:
            _LOGGER.debug("'See more' expanded")

        ## extract data
        mainbutton_list = main_section.find_elements(By.CSS_SELECTOR, "[role='button']")
        for button in mainbutton_list:
            found_data = []
            span_list = button.find_elements(By.TAG_NAME, "span")
            # span_list = button.select('span')
            for span in span_list:
                children = span.find_elements(By.XPATH, "*")
                if len(children) > 0:
                    continue
                content = span.text
                content.strip()
                ## replace strange whitespaces (e.g. non-breaking space) with regular space
                content = " ".join(content.split())
                found_data.append(content)
            if found_data:
                main_data_dict["title"] = found_data[1]
                main_data_dict["place"] = found_data[2]
                main_data_dict["event_date"] = found_data[0]
                break
        if not main_data_dict:
            _LOGGER.warning("unable to get main data")
            return None

        # source_code = script.get_attribute("outerHTML")

        main_data_dict = {"id": event_id, "type": "event", "url": details_url} | main_data_dict

        ## find description
        span_list = main_section.find_elements(By.CSS_SELECTOR, "span")
        for span in span_list:
            try:
                description = span.text
                see_less_pos = description.index("See less")
                if see_less_pos >= 0:
                    description = description[:see_less_pos]
                description = description.strip()
                main_data_dict["content"] = description

            # ruff: noqa: PERF203
            except ValueError:
                pass

            else:
                _LOGGER.debug("found description")
                return main_data_dict

        _LOGGER.error("could not get post description")
        # curr_size = self.driver.get_window_size()
        # self.driver.set_window_size(curr_size["width"], curr_size["height"] * 2)
        self._take_screenshot(event_id)
        return None

    # def _find_leaf_elements(self, element, selector: By, value: str):
    #     ret_list = []
    #     found_list = element.find_elements(selector, value)
    #     while found_list:
    #         item = found_list.pop(0)
    #         item_elements = self._find_leaf_elements(item, selector, value)
    #         if not item_elements:
    #             ## no matching children - leaf element
    #             ret_list.append(item)
    #     return ret_list

    def _open_get_articles(self, page_id):
        url = f"{MAIN_URL}/{page_id}/?locale=en"
        _LOGGER.debug("opening url: %s", url)
        self.driver.get(url)

        self.title = self.driver.title

        self._store_screenshot("/tmp/facebook/01_after_open.png")  # nosec
        self._accept_cookies()
        self._store_screenshot("/tmp/facebook/02_after_cookies.png")  # nosec
        self._close_login_popup()
        self._store_screenshot("/tmp/facebook/03_after_login.png")  # nosec
        self._hide_login_bar()
        self._store_screenshot("/tmp/facebook/04_after_hide_bar.png")  # nosec

        # article_list = self.driver.find_elements(By.CSS_SELECTOR, "div[data-pagelet]")
        try:
            _LOGGER.info("waiting for articles")
            return WebDriverWait(self.driver, 5).until(
                expected_conditions.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, "div[data-pagelet^='TimelineFeedUnit_']"),
                ),
            )

        except selenium.common.exceptions.TimeoutException:
            screenshot_path = "/tmp/facebook/05_articles.png"  # nosec
            _LOGGER.error("could not find posts - screenshot taken: %s", screenshot_path)
            self._store_screenshot(screenshot_path)
            return []

    def _is_page_not_available(self) -> bool:
        try:
            # _error_message = WebDriverWait(self.driver, 3).until(
            #     EC.presence_of_element_located((
            #         By.XPATH,
            #         "//*[contains(text(), \"The page isn't available right now\")]"
            #     ))
            # )

            # _error_message =
            self.driver.find_elements(By.XPATH, '//*[contains(text(), "The page isn\'t available right now")]')

        except selenium.common.exceptions.TimeoutException:
            return False

        _LOGGER.warning("Facebook page is unavailable")
        # return True

        ## clicking reload button
        try:
            reload_button = WebDriverWait(self.driver, 5).until(
                expected_conditions.element_to_be_clickable(
                    (
                        By.XPATH,
                        (
                            "//*[self::button or self::a][.//text()[contains(., 'Reload page')] "
                            "or contains(text(), 'Reload page')]"
                        ),
                    ),
                ),
            )

            reload_button.click()
            _LOGGER.info("clicked Facebook reload button")

        except selenium.common.exceptions.TimeoutException:
            _LOGGER.warning("could not find Facebook reload button")
            return True

        # completed
        return True

    def _store_screenshot(self, screenshot_path: str):
        path = Path(screenshot_path)
        path.parent.mkdir(parents=True, exist_ok=True)

        _LOGGER.info("screenshot taken: %s", screenshot_path)
        self.driver.save_full_page_screenshot(screenshot_path)  # nosec
        # self.driver.save_screenshot(screenshot_path)  # nosec

    ## expand post description to see whole content
    def _expand_see_more(self, item) -> bool:
        mainbutton_list = item.find_elements(By.CSS_SELECTOR, "[role='button']")
        for button in mainbutton_list:
            children = button.find_elements(By.XPATH, "*")
            if len(children) > 0:
                continue
            if "See more" not in button.text:
                continue

            try:
                return self._click_item(button)
            except selenium.common.exceptions.ElementClickInterceptedException:
                ## obscured by other element - try to hide by CSS
                return False

            return True
        return False

    def _click_item(self, element, timeout=5, retries=3):
        wait = WebDriverWait(self.driver, timeout)

        for attempt in range(retries):
            try:
                wait.until(lambda _: element.is_displayed() and element.is_enabled())

                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center'});",
                    element,
                )

                element.click()

            except selenium.common.exceptions.TimeoutException:
                _LOGGER.warning(
                    "click timeout (attempt %d/%d): %s",
                    attempt + 1,
                    retries,
                    element,
                )

                if attempt == retries - 1:
                    self._store_screenshot("/tmp/facebook/click_intercepted.png")  # nosec
                    raise

                time.sleep(0.5)

            except selenium.common.exceptions.ElementClickInterceptedException:
                _LOGGER.warning(
                    "click intercepted (attempt %d/%d): %s",
                    attempt + 1,
                    retries,
                    element,
                )

                if attempt == retries - 1:
                    self._store_screenshot("/tmp/facebook/click_intercepted.png")  # nosec
                    raise

                time.sleep(0.5)

            except selenium.common.exceptions.StaleElementReferenceException:
                _LOGGER.debug("element became stale, retrying")
                time.sleep(0.5)

            else:
                # completed
                return True

        return False

    def _take_screenshot(self, screenshot_id):
        screenshot_path = f"/tmp/facebook/screenshot_{screenshot_id}.png"  # nosec
        self._store_screenshot(screenshot_path)

    def _accept_cookies(self):
        _LOGGER.debug("closing cookies popup")
        cookie_button_list = self.driver.find_elements(By.CSS_SELECTOR, "[aria-label='Allow all cookies']")
        for item in cookie_button_list:
            if not item.text:
                continue
            item.click()

    def _close_login_popup(self):
        _LOGGER.debug("closing login popup")
        wait = WebDriverWait(self.driver, 5)
        for _rep in range(3):
            try:
                close_button_list = self.driver.find_elements(By.CSS_SELECTOR, "[aria-label='Close']")
                if not close_button_list:
                    _LOGGER.debug("login popup items not found")
                    return

                for close_element in close_button_list:
                    # button_items = item.find_elements(By.TAG_NAME, "i")
                    # if not button_items:
                    #     _LOGGER.warning("could not close login popup")
                    #     time.sleep(1.0)
                    #     break
                    # button = button_items[0]
                    if not close_element.is_displayed():
                        continue

                    wait.until(expected_conditions.element_to_be_clickable(close_element))

                    close_element.click()
                    return

                _LOGGER.debug("waiting for login popup close button")
                time.sleep(1.0)

            except selenium.common.exceptions.ElementClickInterceptedException:
                self._store_screenshot("/tmp/facebook/login_popup_click_intercepted.png")  # nosec
                raise

    def _hide_login_bar(self):
        _LOGGER.debug("hiding login bar")
        ## bottom bar
        bottom_list = self.driver.find_elements(By.CSS_SELECTOR, "div[data-nosnippet]")
        for item in bottom_list:
            self.driver.execute_script("arguments[0].style.visibility='hidden'", item)

    def _init_driver(self) -> webdriver.Firefox:
        return init_selenium_driver(headless=self.headless)


## datetime format fields:
##        https://docs.python.org/3/library/datetime.html#strftime-strptime-behavior
##
def pub_string_to_date(pub_text) -> dt.datetime:
    with setlocale("C"):
        ## try to parse date in format "<days number>d", eg. "5d"
        if len(pub_text) <= 3 and pub_text.endswith("d"):
            suffix = pub_text.index("d")
            num_day = int(pub_text[:suffix])
            today_date = dt.datetime.now(tz=dt.timezone.utc).astimezone()
            midnight = dt.datetime.combine(today_date, dt.time())
            midnight = midnight - dt.timedelta(days=num_day)
            return add_timezone(midnight)

        ## try to parse date in format
        ## "<month name> <day number> at <hour_number>:<min_number> {AM|PM}", eg. "September 8 at 3:50 PM"
        try:
            item_date = None
            item_date = dt.datetime.strptime(pub_text, "%B %d at %I:%M %p")
            ## set current year
            now_date = dt.datetime.now(tz=dt.timezone.utc).astimezone()
            now_timezone = now_date.tzinfo
            item_date = item_date.replace(year=now_date.year, tzinfo=now_timezone)
            if item_date > now_date:
                ## subtract one year
                item_date = item_date.replace(year=item_date.year - 1)

        except ValueError:
            ## could not parse
            pass

        else:
            return item_date

        ## try to parse date in format "<month name> <day number>", eg. "July 9"
        try:
            item_date = None
            item_date = dt.datetime.strptime(pub_text, "%B %d")
            ## set current year
            now_date = dt.datetime.now(tz=dt.timezone.utc).astimezone()
            now_timezone = now_date.tzinfo
            item_date = item_date.replace(year=now_date.year, tzinfo=now_timezone)
            if item_date > now_date:
                ## subtract one year
                item_date = item_date.replace(year=item_date.year - 1)

        except ValueError:
            ## could not parse
            pass

        else:
            return item_date

        _LOGGER.error("unable to convert post pub date: '%s'", pub_text)
        return None


def extract_event_id_from_url(event_url: str):
    ## https://www.facebook.com/events/{event_id}/?params
    url_content = event_url.split("/")
    if len(url_content) < 6:
        _LOGGER.error("could not get event id - unknown url format: %s", url_content)
        return None
    if url_content[3] != "events":
        _LOGGER.error("could not get event id - unknown url format: %s", url_content)
        return None

    url_tail = url_content[4]
    url_tail_items = url_tail.split("?")
    return url_tail_items[0]


def extract_post_id_from_url(post_url: str):
    ## https://www.facebook.com/{page_id}/posts/{post_id}?params
    url_content = post_url.split("/")
    if len(url_content) < 6:
        _LOGGER.error("could not get post id - unknown url format: %s", url_content)
        return None
    if url_content[4] != "posts":
        _LOGGER.error("could not get post id - unknown url format: %s", url_content)
        return None

    url_tail = url_content[5]
    url_tail_items = url_tail.split("?")
    return url_tail_items[0]


def get_content_title(content, length):
    if len(content) < length:
        return content
    space_pos = content.rfind(" ", 0, 40)
    if space_pos < 0:
        space_pos = 40
    return content[:space_pos] + "..."


LOCALE_LOCK = threading.Lock()


@contextmanager
def setlocale(name):
    with LOCALE_LOCK:
        saved = locale.setlocale(locale.LC_ALL)
        try:
            yield locale.setlocale(locale.LC_ALL, name)
        finally:
            locale.setlocale(locale.LC_ALL, saved)
