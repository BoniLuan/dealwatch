from django.http import HttpResponse

FRAGMENT_HEADER = "X-DealWatch-Fragment"


def wants_fragment(request, name):
    return request.headers.get(FRAGMENT_HEADER) == name


def dialog_redirect(request, response):
    if wants_fragment(request, "dialog"):
        return HttpResponse(status=204, headers={"X-DealWatch-Location": response.url})
    return response
