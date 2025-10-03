import requests, json, logging
from .logger import Logger

@Logger(logging.ERROR)
def _get_bundles(bundle):
    url = f"https://www.humblebundle.com/{bundle}"
    response = requests.get(url)
    content = response.text
    start_index = content.find('<script id="landingPage-json-data" type="application/json">')
    start_index += len('<script id="landingPage-json-data" type="application/json">')
    end_index = content.find('</script>', start_index)
    json_data = content[start_index:end_index]
    json_loaded = json.loads(json_data)
    bundle_data = json_loaded['data'][bundle]['mosaic']
    return(bundle_data)

@Logger(logging.ERROR)
def _get_choice(month, year):
    url = f"https://www.humblebundle.com/membership/{month}-{year}"
    response = requests.get(url)
    content = response.text
    start_index = content.find('<script id="webpack-monthly-product-data" type="application/json">')
    start_index += len('<script id="webpack-monthly-product-data" type="application/json">')
    end_index = content.find('</script>', start_index)
    json_data = content[start_index:end_index]
    json_loaded = json.loads(json_data)
    choice_data = json_loaded['contentChoiceOptions']['contentChoiceData']
    return(choice_data)

@Logger(logging.ERROR)
def _get_bundle_games(url):
    response = requests.get(url)
    content = response.text
    start_index = content.find('<script id="webpack-bundle-page-data" type="application/json">')
    start_index += len('<script id="webpack-bundle-page-data" type="application/json">')
    end_index = content.find('</script>', start_index)
    json_data = content[start_index:end_index]
    json_loaded = json.loads(json_data)
    choice_data = json_loaded['bundleData']
    return(choice_data)

class _Login():
    session = requests.Session()

    @classmethod
    @Logger(logging.ERROR)
    def login(self, username: str, password: str, google_auth: str = None, recaptcha_challenge: str = None, recaptcha_response: str = None):
        url = 'https://www.humblebundle.com'
        loginURL = 'https://www.humblebundle.com/login'
        headers = {
            'Accept': 'application/json',
            'Accept-Charset': 'utf-8',
            'Keep-Alive': 'true',
            'X-Requested-By': 'hb_android_app',
            'User-Agent': 'Apache-HttpClient/UNAVAILABLE (java 1.4)'
            }
        
        payload = {
            'username': username,
            'password': password,
            'authy_token': google_auth,
            'recaptcha_challenge_field': recaptcha_challenge,
            'recaptcha_response_field': recaptcha_response
            }
        self.session.get(url)
        response = self.session.post(url=loginURL,headers=headers, data=payload)
        return response