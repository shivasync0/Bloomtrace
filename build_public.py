"""Create a public demo with only synthetic audit results. No local database access."""
import json
from pathlib import Path

from checks import export_csv, sample_data


root = Path(__file__).resolve().parent
public = root / "site" / "public"
public.mkdir(exist_ok=True)
for kind in ("batch", "policy", "campaign"):
    data = sample_data(kind)
    (public / f"{kind}.json").write_text(json.dumps(data), encoding="utf8")
    (public / f"{kind}.csv").write_bytes(export_csv(data["rows"], False, kind).body)
    if kind == "campaign":
        (public / "corrected.csv").write_bytes(export_csv(data["rows"], True, kind).body)

html = (root / "index.html").read_text(encoding="utf8")
html = html.replace("</head>", """<style>
.rule-box,.audit-form,.audit-form + .audit-output,.workspace{display:none!important}
.try-sample{margin:0}
.sample-result{margin-top:20px}
</style></head>""")
html = html.replace("if (location.protocol.startsWith('http'))", "if (false)")
html = html.replace("if (!location.protocol.startsWith('http'))", "if (false)")
html = html.replace("fetch('/api/checks'+path,", "fetch('/'+path.split('/').pop()+'.json',")
html = html.replace("const url='/api/checks/'+(audit.sample?'samples/'+audit.kind:audit.id)+'/csv';",
                    "const url='/'+audit.kind+'.csv';")
html = html.replace("url+'?corrected=true'", "'/corrected.csv'")
html = html.replace("Back to my data", "Close sample")
html = html.replace("    sheet.prepend(sampleButton,preview);", """
    sheet.prepend(sampleButton,preview);
    const caption=document.createElement('p');
    caption.className='problem-note';
    caption.textContent={
      batch:'Test 40 recorded decisions against a 15-day return policy.',
      policy:'Compare a store policy with an outdated chatbot FAQ.',
      campaign:'Find outdated return windows across 12 campaigns.'
    }[form.dataset.kind];
    sheet.prepend(caption);
    """)
(public / "index.html").write_text(html, encoding="utf8")
