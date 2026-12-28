import urllib.parse


def post_init_hook(env):
    base_url = env["ir.config_parameter"].sudo().get_param("web.base.url")
    netloc = urllib.parse.urlparse(base_url).netloc
    first_subdomain = netloc.split(".")[0] if netloc else ""

    if first_subdomain:
        app_url = f"https://{first_subdomain}.roomdoo.com"
        env["ir.config_parameter"].sudo().set_param("roomdoo_app_url", app_url)
