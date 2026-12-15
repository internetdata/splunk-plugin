"""Run by `ucc-gen build` after it renders the add-on into output/.

UCC writes restmap.conf and web.conf itself, and a file of the same name under package/ would replace its
stanzas, so the lookup and status endpoints' stanzas live in extra/ and are appended here. The settings
endpoint UCC generates is pointed at AccountHandler, which checks a key with InternetData before it's saved, and
every REST stanza names the Python it runs on, as Splunk Cloud's vetting requires (Splunk 9, which predates the
setting, runs the same code on its 3.9).
"""

import os
import shutil


def additional_packaging(ta_name):
    out = os.path.join("output", ta_name)
    # UCC serves a custom component from appserver/static/js/build/custom/; its source lives in ui/, away from a
    # path a build tree's ignore rules would hide.
    custom = os.path.join(out, "appserver", "static", "js", "build", "custom")
    os.makedirs(custom, exist_ok=True)
    shutil.copy(os.path.join("ui", "key_status.js"), custom)
    for conf in ("restmap.conf", "web.conf"):
        with open(os.path.join("extra", conf)) as extra, open(os.path.join(out, "default", conf), "a") as target:
            target.write("\n" + extra.read())
    _require_python(os.path.join(out, "default", "restmap.conf"))
    handler = os.path.join(out, "bin", ta_name + "_rh_settings.py")
    with open(handler) as f:
        source = f.read()
    if "handler=AdminExternalHandler," not in source:
        raise SystemExit(handler + " no longer names AdminExternalHandler: point it at AccountHandler by hand")
    source = source.replace("handler=AdminExternalHandler,", "handler=AccountHandler,")
    source = source.replace("import logging\n", "import logging\n\nfrom internetdata_rh_account import AccountHandler\n", 1)
    with open(handler, "w") as f:
        f.write(source)


def _require_python(path):
    """`python.required = 3.13` beside python.version on every stanza of a REST conf that runs Python, as
    AppInspect's cloud checks want both."""
    lines = []
    with open(path) as f:
        for line in f:
            lines.append(line)
            if line.startswith("[admin_external:") or line.startswith("[script:"):
                lines.append("python.required = 3.13\n")
    with open(path, "w") as f:
        f.writelines(lines)
