from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..advising import institution_domain
from ..workflow_web import validate_url

SERVER_NAME = 'icompass-official-research'
SERVER_VERSION = '1.0.0'
TOOL_NAME = 'read_official_page'
MAX_RESULT_BYTES = 500000
URL = Annotated[str, Field(min_length=8, max_length=2000)]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ReadPageRequest(Strict):
    url: URL


class OfficialPage(Strict):
    url: URL
    requested_url: URL
    title: str = Field(max_length=300)
    text: str = Field(min_length=100, max_length=90000)
    links: list[URL] = Field(default_factory=list, max_length=35)


class ReadScope(Strict):
    domain: str = Field(min_length=3, max_length=253)
    urls: list[URL] = Field(min_length=1, max_length=300)

    @model_validator(mode='after')
    def official_only(self):
        validate_url('https://' + self.domain)
        if institution_domain('https://' + self.domain) != self.domain:
            raise ValueError('Scope must identify the official school domain.')
        for url in self.urls:
            self.check(url)
        return self

    def check(self, url):
        validate_url(url)
        if institution_domain(url) != self.domain:
            raise ValueError('URL is outside the official school scope.')


class ToolFailure(Strict):
    code: str = Field(max_length=80)
    retryable: bool = False


def checked_page(raw, requested_url, scope):
    page = OfficialPage.model_validate({'requested_url': requested_url, **raw})
    if page.requested_url != requested_url:
        raise ValueError('Requested URL does not match the response.')
    scope.check(page.url)
    # Never turn tool output into permission to read another school/private endpoint.
    safe_links = []
    for url in page.links:
        try:
            scope.check(url)
        except ValueError:
            continue
        if url not in safe_links:
            safe_links.append(url)
    return page.model_copy(update={'links': safe_links})
