"""Writes lambda_function.paste.py (git-ignored): lambda_function.py with the Hub and Cloudflare Access secrets filled in,
ready to paste into the Alexa-hosted code editor. Usage: python3 make_paste.py [token-file]  (default ~/.config/gsd/tokens/alexa)"""
import pathlib, re, sys
here = pathlib.Path(__file__).parent
cfg = pathlib.Path.home() / ".config/gsd"
tok_file = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else cfg / "tokens/alexa"
env = dict(l.split("=", 1) for l in (cfg / "cf-access.env").read_text().split("\n") if "=" in l and not l.startswith("#"))
vals = {"HUB_TOKEN": tok_file.read_text().strip(),
        "CF_ACCESS_CLIENT_ID": env["CF_ACCESS_CLIENT_ID"].strip().strip('"'),
        "CF_ACCESS_CLIENT_SECRET": env["CF_ACCESS_CLIENT_SECRET"].strip().strip('"')}
src = (here / "lambda_function.py").read_text()
for k, v in vals.items():
    src, n = re.subn(rf'^{k} = os.environ.get\("{k}", ""\)', f'{k} = "{v}"', src, count=1, flags=re.M)
    assert n == 1, k
out = here / "lambda_function.paste.py"
out.write_text(src); out.chmod(0o600)
print(f"wrote {out}")
