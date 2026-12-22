* Go to  FastAPI > FastAPI endpoints  and create a new one with the data:
    * Name: PMS API
    * App: PMS API
    * Root path: /pmsApi
    * User: PMS Fastapi
* After the creation push the sync registry button and restart the Odoo server.
* In the property form, tab Settings, the Online check-in group chooses
  which guest fields the online check-in asks: the gender, the birthdate
  and the identity document (type, number and issuing country). Only the
  identity document is asked by default. The check-in localization decides
  which guests each option applies to.

Browser access (CORS) is set in Settings > Technical > System Parameters. The
legacy API of ``pms_api_rest`` reads the same parameters:

* ``roomdoo_app_url``: origin of the web app, e.g. ``https://app.example.com``.
  A single origin, never a list: links to the web app are built from it too.
  Its pages may call the API with credentials (cookies). When it is empty,
  ``*`` or ``null``, any origin may call the API, without credentials.
* ``roomdoo_app_extra_origins``: further origins allowed to call the API from a
  browser, for clients served from their own host, e.g.
  ``https://other.example.com``. Each one is trusted as much as the web app,
  credentials included, so list only hosts you trust, served over ``https``.
  Exact origins, written as the browser sends them (``scheme://host[:port]``,
  host in lowercase, no default port, no path, no wildcards): anything else
  never matches. Separated by commas, spaces or line breaks. Ignored when
  ``roomdoo_app_url`` is empty, ``*`` or ``null``.

A change saved on that screen applies without a restart. One written straight
into the database, or from an Odoo shell that does not call
``env.registry.signal_changes()`` after committing, only applies after a
restart. A worker serving several databases may also, rarely, keep the previous
list for this API: restart when a change does not show, and after removing an
origin that must stop working at once. Even then, browsers may reuse a
preflight answer they already have, for up to 24 hours on the legacy API and 10
minutes on this one.

Required steps at the next login
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

In the user form (Preferences tab, group *Required at the next login in the
app*) or from the list of users (Action menu), an administrator can require:

* **Renew password at next login**: the next login through the app asks for a
  new password. It is cleared once done.
* **Require a strong password**: a password that breaks the password policy
  has to be replaced at the next login. The policy is public at
  ``GET /password-policy``: ``pms_api_rest.password_min_length`` characters
  (12 by default, never fewer than ``auth_password_policy.minlength``), upper
  and lower case letters, a number and a symbol, without the login in it, and
  different from the current password.
* **Require two-factor authentication**: logins ask to set it up for as long
  as it is off.

Marking an account ends its sessions in the app, so that its next login asks
for the steps. Until they are taken, the account gets no session: the login
answers ``401`` naming the next step, the logins that cannot ask for the steps
(``/api/login``, XML-RPC and JSON-RPC with a password) take API keys only, and
the back office sends the user to the app.

Whoever knows the password can take the steps first. Do not mark an account
whose password may have been stolen: reset it by email instead. Never mark
the account of an API client: nobody is in front of it to take the steps.
