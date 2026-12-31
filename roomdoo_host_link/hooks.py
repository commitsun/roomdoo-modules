def post_init_hook(env):
    """Adopt the technical user the operations tools already use, or create it."""
    env["roomdoo.host.link"]._ensure_technical_user()
