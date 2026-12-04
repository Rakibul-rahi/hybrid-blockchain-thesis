"""
Builds docs/User_Guide.pdf.

    python docs/build_user_guide.py
"""

import math
import os

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, Preformatted,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "User_Guide.pdf")

NAVY = colors.HexColor("#12233f")
BLUE = colors.HexColor("#1d5fd1")
GREY = colors.HexColor("#5a6578")
LIGHT = colors.HexColor("#eef2f8")
RULE = colors.HexColor("#c9d2e0")
WARN = colors.HexColor("#fff6dc")
WARN_RULE = colors.HexColor("#d9a400")

base = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=base["Normal"], fontName="Helvetica", fontSize=10,
                      leading=14.5, textColor=colors.HexColor("#1c2430"), spaceAfter=6)
H1 = ParagraphStyle("h1", parent=BODY, fontName="Helvetica-Bold", fontSize=17, leading=21,
                    textColor=NAVY, spaceBefore=4, spaceAfter=8)
H2 = ParagraphStyle("h2", parent=BODY, fontName="Helvetica-Bold", fontSize=12.5, leading=16,
                    textColor=BLUE, spaceBefore=10, spaceAfter=5)
H3 = ParagraphStyle("h3", parent=BODY, fontName="Helvetica-Bold", fontSize=10.5, leading=14,
                    textColor=NAVY, spaceBefore=6, spaceAfter=3)
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=14, bulletIndent=3, spaceAfter=3)
STEP = ParagraphStyle("step", parent=BODY, leftIndent=18, bulletIndent=0, spaceAfter=4)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=9, leading=12, spaceAfter=0)
CELLB = ParagraphStyle("cellb", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white)
CODE = ParagraphStyle("code", fontName="Courier", fontSize=9, leading=12,
                      textColor=colors.HexColor("#0f1b2d"))
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8.5, leading=11.5, textColor=GREY)
TITLE = ParagraphStyle("title", parent=BODY, fontName="Helvetica-Bold", fontSize=26, leading=31,
                       textColor=NAVY, alignment=TA_CENTER, spaceAfter=10)
SUB = ParagraphStyle("sub", parent=BODY, fontSize=13, leading=17, textColor=GREY,
                     alignment=TA_CENTER, spaceAfter=4)

WIDTH = A4[0] - 40 * mm
story = []


def p(text):
    story.append(Paragraph(text, BODY))


def h1(text):
    story.append(Paragraph(text, H1))
    line = Table([[""]], colWidths=[WIDTH], rowHeights=[2])
    line.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 1.2, BLUE)]))
    story.append(line)
    story.append(Spacer(1, 4))


def h2(text):
    story.append(Paragraph(text, H2))


def h3(text):
    story.append(Paragraph(text, H3))


def bullets(items):
    for item in items:
        story.append(Paragraph(item, BULLET, bulletText="•"))
    story.append(Spacer(1, 3))


def steps(items):
    for i, item in enumerate(items, 1):
        story.append(Paragraph(item, STEP, bulletText=f"{i}."))
    story.append(Spacer(1, 3))


def code(text):
    block = Table([[Preformatted(text.strip("\n"), CODE)]], colWidths=[WIDTH])
    block.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story.append(block)
    story.append(Spacer(1, 7))


def note(text, warn=False):
    box = Table([[Paragraph(text, CELL)]], colWidths=[WIDTH])
    box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), WARN if warn else LIGHT),
        ("LINEBEFORE", (0, 0), (0, -1), 3, WARN_RULE if warn else BLUE),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    story.append(box)
    story.append(Spacer(1, 8))


def table(header, rows, widths):
    data = [[Paragraph(c, CELLB) for c in header]]
    data += [[Paragraph(str(c), CELL) for c in row] for row in rows]
    total = float(sum(widths))
    t = Table(data, colWidths=[WIDTH * w / total for w in widths], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
        ("GRID", (0, 0), (-1, -1), 0.4, RULE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(t)
    story.append(Spacer(1, 9))


def c(text):
    return f'<font face="Courier" size="9">{text}</font>'


# ── architecture diagram ────────────────────────────────────
def _box(d, x, y, w, h, title, lines, fill=LIGHT, border=BLUE):
    d.add(Rect(x, y, w, h, rx=5, ry=5, fillColor=fill, strokeColor=border, strokeWidth=1.2))
    d.add(String(x + w / 2, y + h - 15, title, fontName="Helvetica-Bold", fontSize=9.5,
                 fillColor=NAVY, textAnchor="middle"))
    for i, line in enumerate(lines):
        d.add(String(x + w / 2, y + h - 29 - i * 11, line, fontName="Helvetica", fontSize=7.8,
                     fillColor=colors.HexColor("#1c2430"), textAnchor="middle"))


def _head(d, x, y, angle):
    size = 6
    left = (x - size * math.cos(angle - 0.4), y - size * math.sin(angle - 0.4))
    right = (x - size * math.cos(angle + 0.4), y - size * math.sin(angle + 0.4))
    d.add(Polygon([x, y, left[0], left[1], right[0], right[1]], fillColor=GREY,
                  strokeColor=GREY, strokeWidth=0.5))


def _link(d, x1, y1, x2, y2, label, label_dx=0, label_dy=4):
    """Two-way arrow with a label at its middle."""
    d.add(Line(x1, y1, x2, y2, strokeColor=GREY, strokeWidth=1))
    angle = math.atan2(y2 - y1, x2 - x1)
    _head(d, x2, y2, angle)
    _head(d, x1, y1, angle + math.pi)
    mx, my = (x1 + x2) / 2 + label_dx, (y1 + y2) / 2 + label_dy
    d.add(String(mx, my, label, fontName="Helvetica-Oblique", fontSize=7.4,
                 fillColor=BLUE, textAnchor="middle"))


def architecture_diagram():
    d = Drawing(WIDTH, 250)
    client_fill = colors.HexColor("#e5f5eb")
    client_rule = colors.HexColor("#2e9e5b")
    _box(d, 0, 75, 125, 80, "Client (your device)",
         ["client_app.py / client_cli.py", "encrypts, splits, locks K,", "rebuilds K, decrypts"],
         client_fill, client_rule)
    _box(d, 0, 195, 125, 50, "Credential issuer", ["issuer/server.py", "signs credentials"])
    _box(d, 185, 175, 140, 70, "Node", ["app.py", "checks records, receipts,", "batches, chain"])
    _box(d, 185, 0, 140, 62, "Storage endpoints (8+)",
         ["em1-em8 emulated, local Kubo,", "Filebase"])
    _box(d, WIDTH - 130, 85, 130, 70, "Authorities (7)",
         ["authority/server.py", "one key share each,", "run the five checks"])
    _link(d, 62, 155, 62, 195, "credential", label_dx=26, label_dy=-3)
    _link(d, 125, 140, 185, 200, "record / receipt", label_dx=-30, label_dy=12)
    _link(d, 125, 90, 185, 35, "shards", label_dx=-12, label_dy=-6)
    _link(d, 125, 118, WIDTH - 130, 118, "proof  /  encrypted partial decryption", label_dy=5)
    d.add(String(245, 160,"K and the plain file never leave the client",
                 fontName="Helvetica-Bold", fontSize=7.8, fillColor=client_rule,
                 textAnchor="middle"))
    return d


# ════════════════════════════════════════════════════════════
# Cover
# ════════════════════════════════════════════════════════════
story.append(Spacer(1, 55 * mm))
story.append(Paragraph("Low-Latency Adaptive<br/>Off-Chain Storage", TITLE))
story.append(Paragraph("User Guide for the Revision 3 Prototype", SUB))
story.append(Spacer(1, 8 * mm))
story.append(Paragraph("How to run it, what it does, and how it works", SUB))
story.append(Spacer(1, 30 * mm))
cover = Table([[Paragraph(
    "<b>In one sentence.</b> The system stores a file so that no single company or person can "
    "lose it, read it or fake it, and so that an allowed reader gets it back quickly. A planner "
    "called LAJTS decides how many pieces, spares and key guards to use.", CELL)]],
    colWidths=[WIDTH * 0.8])
cover.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                           ("BOX", (0, 0), (-1, -1), 0.6, RULE),
                           ("LEFTPADDING", (0, 0), (-1, -1), 12),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                           ("TOPPADDING", (0, 0), (-1, -1), 10),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
cover.hAlign = "CENTER"
story.append(cover)
story.append(Spacer(1, 40 * mm))
story.append(Paragraph("AUST CSE Thesis Prototype &nbsp;|&nbsp; Python 3.12 &nbsp;|&nbsp; "
                       "Windows, macOS, Linux", SUB))
story.append(PageBreak())

# ════════════════════════════════════════════════════════════
# Contents
# ════════════════════════════════════════════════════════════
h1("Contents")
table(["#", "Section", "What you will find"], [
    ["1", "The system at a glance", "The parts, how they connect, and the known limits"],
    ["2", "What you need", "Software and optional accounts"],
    ["3", "Install", "One-time installation (PowerShell, Command Prompt, macOS / Linux)"],
    ["4", "Start the system", "The two commands that bring everything up"],
    ["5", "First upload and read", "A ten-minute walkthrough in the web interface"],
    ["6", "Sharing with another person", "Running a second identity on the same machine"],
    ["7", "The command line", "Every client command"],
    ["8", "The node dashboard", "What each tab shows"],
    ["9", "Features", "Everything the system does"],
    ["10", "How it works", "Upload, read, the record, the five checks, and LAJTS"],
    ["11", "Running the evaluation", "Part A, Part B and Part C, and how to read the results"],
    ["12", "Configuration", "The .env settings"],
    ["13", "Maintenance", "Health check, resetting, where data lives"],
    ["14", "Troubleshooting", "Common problems and fixes"],
    ["15", "Code map", "Which file implements which part"],
    ["16", "Glossary", "The terms used in this guide"],
], [6, 34, 60])

# ════════════════════════════════════════════════════════════
h1("1. The system at a glance")
p("The prototype is a research implementation of the Revision 3 pipeline. It runs end to end "
  "on one machine: every server is a separate local process, so the whole deployment can be "
  "started, measured and attacked from a laptop. It is not a hardened production service.")
p("It is made of five kinds of party. The most important rule is that the file key <b>K</b> "
  "and the plain file exist only on the client. Everything the other parties hold is either "
  "public or encrypted.")
story.append(architecture_diagram())
story.append(Spacer(1, 8))
table(["Party", "Program", "In one line"], [
    ["Client", c("client_app.py") + ", " + c("client_cli.py"),
     "The owner's or reader's device. Does all encryption and decryption"],
    ["Node", c("app.py"), "Accepts signed file records, returns receipts, batches records and "
                          "anchors them on the chain. Never sees K or a plain file"],
    ["Storage endpoints", c("storage/emulated_endpoint.py") + ", the local Kubo node ("
     + c("testbed/kubo.py") + "), Filebase", "Each holds one encrypted shard of a file"],
    ["Authorities", c("authority/server.py") + " (x7)",
     "Each holds one share of a decryption key and helps a permitted reader unlock K"],
    ["Credential issuer", c("issuer/server.py"), "Gives readers digital passes (credentials)"],
], [18, 34, 48])
p("The node also copies each batch of records to several storage providers. That traffic is "
  "between the node and the providers and is not drawn above.")
h2("The storage pool")
p("Every shard goes to a different <b>failure domain</b>: endpoints that would fail together "
  "count as one. With every provider configured, the pool has 10 endpoints in 10 domains.")
table(["Endpoint", "Kind", "Round trip / bandwidth", "Notes"], [
    ["em1 to em8", "Emulated", "20-70 ms, 1.0-2.0 MB/s",
     "Local processes with injected delay and bandwidth, ports 7101-7108"],
    [c("kubo-local"), "Real IPFS, local", "about 8 ms, local disk speed",
     "Kubo started by the testbed; offline by default. Ranked first by LAJTS because it is local"],
    [c("filebase"), "Real, hosted", "about 0.5-1 s", "One account and one bucket for shards "
                                                     "and batches"],
    ["Remote Kubo nodes", "Real IPFS, remote", "depends on the machine",
     "Optional, listed in KUBO_ENDPOINTS"],
], [18, 17, 25, 40])
p("Batches are copied to three domains, real providers first: normally Filebase, the local Kubo "
  "node and em1. Without any real provider the system runs fully on em1 to em8.")
h2("Known limits")
bullets([
    "The <b>full</b> evaluation (30 reads per cell at thesis file sizes) takes a long time. "
    "Results produced with <b>--quick</b> are for checking that everything runs, not for "
    "reporting.",
    "The <b>local Kubo node</b> is real IPFS software, but it runs on the same machine, so its "
    "latency is close to zero and LAJTS ranks it first. Say so when you report results that "
    "use it.",
])
h2("Limits to state in the thesis")
bullets([
    "The 8 storage endpoints named <b>em1 to em8</b> and the 7 authorities are local processes "
    "with injected delay and bandwidth. Results from them are <b>emulated</b>.",
    "Key shares are dealt once by a trusted setup script. Distributed key generation is future work.",
    "A reader who already obtained a file key keeps it. Revocation needs re-encryption (future work).",
    "The threshold cryptography is written in plain Python and is not constant-time.",
    "Owner keys on the client are stored unencrypted in the <b>client_data</b> folder.",
])
note("<b>Keep real keys out of shared files.</b> Real provider keys belong only in " + c(".env") +
     ", which git ignores. " + c(".env.example") + " must hold placeholders. If real keys were "
     "ever written into a committed file or a copy outside the project, they stay readable in git "
     "history or in that copy: rotate them in the provider's console.", warn=True)

# ════════════════════════════════════════════════════════════
h1("2. What you need")
table(["Item", "Needed?", "Notes"], [
    ["Python 3.12 (64-bit)", "Required", "Developed and tested on 3.12 on Windows 11. Newer "
                                         "versions may lack packages for ursa-bbs-signatures"],
    ["A code editor", "Recommended", "VS Code with the Python extension. Select the project's "
                                     ".venv as the interpreter"],
    ["Git", "Recommended", "To keep the project history"],
    ["The packages in requirements.txt", "Required",
     "flask, cryptography, requests, boto3, python-dotenv, waitress, ursa-bbs-signatures"],
    ["Free local ports", "Required", "5000 (node), 5050 (client), 7101-7108, 7201-7207, 7300; "
                                      "5001, 8180 and 4101 for the local Kubo node"],
    ["Kubo (the ipfs program)", "Recommended", "A real IPFS node on this machine. Download the "
     "Windows build from the Kubo releases page and put ipfs.exe in " + c("tools/kubo/") +
     " next to the project folder, or set KUBO_BIN"],
    ["Filebase account", "Optional", "One account and one bucket. Adds a real storage provider "
                                     "and a real batch replica"],
    ["Kubo nodes on other machines", "Optional", "Each one becomes its own failure domain"],
    ["Internet", "Optional", "Only for the real providers. The emulated testbed works offline"],
], [30, 16, 54])
p("Without any provider account the system still works fully, on the 8 emulated endpoints.")

h1("3. Install")
p("Install Python 3.12 first. On Windows, tick <b>Add python.exe to PATH</b> in the installer. "
  "Then open a terminal in the project folder (the one that contains " + c("app.py") + ").")
p("The virtual environment (" + c(".venv") + ") belongs to one Python installation. If Python "
  "was reinstalled or moved, for example after a fresh Windows install, delete the old "
  + c(".venv") + " folder and create it again with the commands below.")
h3("Windows, PowerShell (the default terminal in VS Code)")
code("""
py -3.12 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
""")
p("If PowerShell says that running scripts is disabled, run this once and try again:")
code("Set-ExecutionPolicy -Scope CurrentUser RemoteSigned")
h3("Windows, Command Prompt (cmd)")
code("""
py -3.12 -m venv .venv
.venv\\Scripts\\activate.bat
pip install -r requirements.txt
""")
h3("macOS / Linux")
code("""
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
""")
p("When the environment is active, the prompt starts with " + c("(.venv)") + ". Activate it in "
  "every new terminal before running any command in this guide. Then check the installation:")
code("""
python -m unittest discover -s tests
python verify_setup.py
""")
p("All unit tests should pass. Before the testbed is started, " + c("verify_setup.py") +
  " warns that the services are not running; that is expected.")
p("<b>Kubo (optional, recommended).</b> Download the Windows build (" + c("kubo_vX_windows-amd64.zip") +
  ") from the Kubo releases page on GitHub, and copy " + c("ipfs.exe") + " to " +
  c("tools/kubo/") + " in the folder that contains the project folder. The testbed finds it "
  "there, creates the node's repository and starts it. Nothing else is needed.")
p("To rebuild the PDF guides in " + c("docs/") + ", also run " + c("pip install reportlab") + ".")
h3("Optional: real providers")
p("Copy " + c(".env.example") + " to " + c(".env") + " and fill in your Filebase "
  "details. To stay fully offline, set " + c("REAL_PROVIDERS=off") + ".")

# ════════════════════════════════════════════════════════════
h1("4. Start the system")
p("The system is made of two separate programs. This separation is the point of Revision 3: "
  "the key and the plain file must never reach the server.")
table(["Program", "Command", "Address"], [
    ["Testbed + node", c("python -m testbed.launch"), "http://127.0.0.1:5000"],
    ["Client (your device)", c("python client_app.py"), "http://127.0.0.1:5050"],
], [26, 40, 34])
h2("Step 1: start the testbed and the node")
code("python -m testbed.launch")
p("The first run creates all keys in " + c("testbed_data") + ". It then starts the local Kubo "
  "node (if the ipfs program is found), 8 emulated storage endpoints, 7 authorities, the "
  "credential issuer and the node. Wait for:")
code("""
[TESTBED] Storage endpoints : em1, em2, em3, em4, em5, em6, em7, em8 (emulated)
[TESTBED] Local Kubo (IPFS) : http://127.0.0.1:5001 (started)
[TESTBED] Authorities       : a1, a2, a3, a4, a5, a6, a7
[TESTBED] Node dashboard    : http://127.0.0.1:5000
[TESTBED] Press Ctrl+C to stop.
""")
p("Leave this terminal open. Press Ctrl+C in it when you want to stop everything.")
h2("Step 2: start the client, in a second terminal")
code("python client_app.py")
p("Open <b>http://127.0.0.1:5050</b> in your browser. The first time it starts, the client "
  "creates your owner key pair and measures every endpoint, which takes a few seconds.")
note("The client page is served on 127.0.0.1 only, on purpose. It handles keys and plain files, "
     "so it must not be reachable from a network.")

# ════════════════════════════════════════════════════════════
h1("5. First upload and read")
p("All of this happens in the client page at http://127.0.0.1:5050.")
h2("A. Get a credential and make a policy (Access tab)")
steps([
    "Open the <b>Access</b> tab.",
    "Under <b>My credentials</b>, leave the attributes as " + c("role=member, project=thesis") +
    ". The enrolment code is filled in for you. Click <b>Request credential</b>.",
    "Under <b>My access policies</b>, leave " + c("role=member, project=thesis") +
    " and click <b>Create policy</b>.",
])
p("The <b>credential</b> is your digital pass. The <b>policy</b> is the owner's rule that says "
  "which pass a reader must hold. A file is always uploaded under one policy.")
h2("B. Upload a file (Upload tab)")
steps([
    "Open the <b>Upload</b> tab and choose a file.",
    "Pick the policy you just created.",
    "Click the blue button. The right-hand panel shows the nine steps with their timings.",
    "The file appears in <b>Files uploaded from this profile</b> with its <b>File ID</b>.",
])
p("Your wait ends at step 7, when the node returns a signed receipt. Batching and anchoring "
  "(steps 8 and 9) happen in the background, within about 15 seconds.")
h2("C. Read it back (Read tab)")
steps([
    "Click <b>Read</b> next to the file, or paste a File ID into the <b>Read</b> tab.",
    "The panel shows the storage branch and the authority branch, which run at the same time, "
    "and a timing bar for each part.",
    "Click <b>Save</b> to store the decrypted file.",
])
h2("D. See what LAJTS decided (LAJTS tab)")
p("The client's <b>LAJTS</b> tab shows this device's own telemetry: the measured round-trip "
  "time, bandwidth and availability of every storage endpoint and authority, and the stored "
  "decision (k, n, t, m and the endpoints) for each file-size class. Click <b>Probe now</b> to "
  "measure again and recompute the decisions. Uploads always use the stored decision, so a "
  "probe is the way to make the client react to a change in the network.")
h2("E. Watch the node (optional)")
p("Open http://127.0.0.1:5000, register a dashboard account, and look at the <b>Overview</b>, "
  "<b>Explorer</b> and <b>LAJTS</b> tabs. A dashboard account only opens the dashboard. It has "
  "nothing to do with your owner key.")

# ════════════════════════════════════════════════════════════
h1("6. Sharing with another person")
p("To play a second person on the same machine, start another client with a different profile "
  "and port. Each profile has its own key, credentials and file list.")
code("python client_app.py --profile bob --port 5051")
steps([
    "Open http://127.0.0.1:5051. This is Bob.",
    "On Bob's <b>Access</b> tab, request a credential with " + c("role=member, project=thesis") + ".",
    "On Bob's <b>Read</b> tab, the list <b>Records on the node</b> shows the owner's file marked "
    "<b>credential matches</b>. Click <b>Read</b>.",
])
p("To see a refusal, start a third profile and request a credential with different attributes, "
  "for example " + c("role=guest") + ". The read is refused on the device before any request is "
  "sent. If a request is sent anyway, every authority refuses it at check 5.")
note("With the default BBS scheme, the authorities learn only the attributes the policy asks for "
     "(role and project). They do not learn Bob's name or which credential he holds.")

# ════════════════════════════════════════════════════════════
h1("7. The command line")
p("Everything the web client does is also available from " + c("client_cli.py") + ". Add "
  + c("--profile NAME") + " before the command to choose an identity.")
table(["Command", "What it does"], [
    [c("whoami"), "Shows your owner key and counts of credentials, policies and files"],
    [c("credential --attr k=v ..."), "Asks the issuer for a credential"],
    [c("policy --require k=v ..."), "Creates an access policy and prints its policy ID"],
    [c("policies"), "Lists your policies"],
    [c("telemetry"), "Measures every endpoint and recomputes the LAJTS decisions"],
    [c("decision"), "Shows the stored decision for each file-size class"],
    [c("upload FILE [--policy ID]"), "Encrypts, splits, locks and uploads a file"],
    [c("get FILE_ID [-o OUT]"), "Reads a file back and prints the timing of each part"],
    [c("list"), "Lists files uploaded from this profile"],
    [c("headers"), "Light client: fetches and checks new block headers"],
], [38, 62])
h3("A complete example")
code("""
python client_cli.py policy --require role=member --require project=thesis
python client_cli.py credential --attr role=member --attr project=thesis
python client_cli.py upload report.pdf
python client_cli.py --profile bob credential --attr role=member --attr project=thesis
python client_cli.py --profile bob get <fileID> -o report_copy.pdf
""")
h3("Light client and full node")
p("By default the client is a <b>light client</b>: it asks the node for the record and checks "
  "its Merkle proof against block headers it holds, which costs one network round. With "
  + c("--mode full") + " the client reads the node's local index on the same machine, so no "
  "round is needed before the two branches start.")
code("python client_cli.py --mode full get <fileID>")

# ════════════════════════════════════════════════════════════
h1("8. The node dashboard")
p("Open http://127.0.0.1:5000 and log in. The node shows public data only.")
table(["Tab", "What it shows"], [
    ["Overview", "The mempool with both batch triggers (record count and waiting time), the "
                 "latest records, and who can see what"],
    ["Records", "Every file record: thresholds, endpoints, owner key, policy ID, anchored or not"],
    ["Explorer", "The chain. Click a block for its hash, Batch CID, Merkle root and records"],
    ["Testbed", "Each storage endpoint and authority: up or down, availability, round-trip time, "
                "bandwidth, and whether it is emulated or real"],
    ["LAJTS", "The decision per size class, the baseline strategies S1 to S5 side by side, and "
              "the full list of feasible and rejected configurations"],
    ["Validators", "Proof-of-Stake validators (existing infrastructure, not the contribution)"],
    ["Audit Log", "Admissions, rejections, anchored batches, logins"],
    ["Metrics", "Admission time, anchoring time, longest wait before anchoring, record size"],
], [18, 82])
note("There is no upload or download on the node, by design. If the server could decrypt files, "
     "threshold decryption would protect nothing.")

# ════════════════════════════════════════════════════════════
h1("9. Features")
h2("Security")
table(["Feature", "What it gives you"], [
    ["Client-side encryption", "AES-256-GCM with a fresh random key per file. The key and the "
                               "plain file never leave the device"],
    ["Labelled threshold encryption (TDH2)",
     "The file key is locked so that t of m authorities must cooperate. The locked key is tied "
     "to one file, one policy and one owner, so it cannot be copied into another record"],
    ["One-time reader key", "Each authority encrypts its reply to a key made for that single "
                            "request. A replayed request returns nothing usable"],
    ["Zero-knowledge access proof (BBS)",
     "A reader proves they hold an allowed credential and reveals only the required attributes. "
     "An ECDSA credential is available as a fallback"],
    ["Validity proofs (DLEQ)", "A reader can detect and discard a fake reply from an authority"],
    ["Signed, self-contained record", "One small record (about 1 KB) holds everything needed to "
                                      "start a read, signed by the owner"],
    ["Integrity everywhere", "Shards are checked against their content IDs, records against "
                             "Merkle proofs, files against the AES-GCM tag"],
], [32, 68])
h2("Availability and storage")
table(["Feature", "What it gives you"], [
    ["Reed-Solomon erasure coding", "The file becomes n shards; any k rebuild it. The same "
                                    "safety as copies for much less storage"],
    ["One shard per failure domain", "Shards are spread over different providers, so one outage "
                                     "cannot remove several shards"],
    ["Multiple storage back-ends", "Emulated endpoints, a local Kubo (IPFS) node, Filebase "
                                   "and remote Kubo nodes behind one interface"],
    ["Automatic replacement", "If an endpoint fails during upload, a spare domain is used instead"],
    ["Batch replication", "Batches are tiny, so they are fully copied to three providers "
                          "(normally Filebase, the local Kubo node and em1)"],
    ["Locally checked CIDs", "The project computes IPFS CIDs itself; they match Kubo and "
                             "Filebase exactly, from 1 KB to 50 MB files"],
], [32, 68])
h2("Speed")
table(["Feature", "What it gives you"], [
    ["LAJTS planner", "Picks (k, n, t, m) and the endpoints for the fastest read that still "
                      "meets the availability, risk and cost limits"],
    ["Parallel branches", "Shards and key shares are fetched at the same time, so the wait is "
                          "the slower of the two, not the sum"],
    ["Hedged requests", "Only the k+1 fastest endpoints are asked. A late shard triggers one "
                        "extra request to a spare"],
    ["Early receipt", "The upload wait ends at the node's receipt; batching is in the background"],
    ["Local content IDs", "No waiting for a provider to report an ID"],
    ["Persistent connections", "Connections are kept open and reused"],
], [32, 68])
h2("Blockchain")
table(["Feature", "What it gives you"], [
    ["Dual-trigger batching", "A batch closes at B records or after a time limit, whichever is first"],
    ["Merkle-anchored batches", "The block hash covers the Batch CID and a Merkle root, so one "
                                "record can be proven without downloading the batch"],
    ["Durable mempool", "A record is written to disk before the receipt is sent"],
    ["Light clients", "A client can verify records using block headers only"],
], [32, 68])
h2("Research tooling")
bullets([
    "A testbed with 8 storage endpoints and 7 authorities, with adjustable delay, bandwidth and faults.",
    "Part A: six strategies under five conditions, with predictor error and oracle regret.",
    "Part B: an ablation ladder B0 to B5 that switches each improvement on in turn.",
    "Part C: seven attacks that must fail.",
    "A health check, a reset script and unit tests.",
])

# ════════════════════════════════════════════════════════════
h1("10. How it works")
h2("The idea in everyday terms")
table(["Everyday picture", "What the system really does"], [
    ["Lock the document in a strong box", "Encrypt the file with AES-256-GCM using a random key K"],
    ["Cut the box into pieces and add spares", "Reed-Solomon makes n shards; any k rebuild the box"],
    ["Put each piece in a different warehouse", "Each shard goes to a different storage provider"],
    ["Put the key in a safe that needs t of m guards", "Threshold encryption locks K"],
    ["Engrave whose document it is on the safe", "The label names the file, the policy and the owner"],
    ["Show the guards a pass, not your ID card", "A zero-knowledge proof of a valid credential"],
    ["Pin a signed receipt on a public board", "The chain stores one small hash per batch"],
    ["A planner decides how many pieces and guards", "LAJTS picks (k, n, t, m)"],
], [45, 55])
h2("Who does what")
table(["Party", "Role", "Can see", "Must never see"], [
    ["Client", "Encrypts, splits, locks K, signs; on reading rebuilds K and decrypts",
     "Everything about its own file", "-"],
    ["Node", "Checks records, batches, anchors, serves proofs", "Public records, ciphertext",
     "K and the plain file"],
    ["Storage provider", "Holds one encrypted shard", "One ciphertext shard",
     "K and the plain file"],
    ["Authority", "Holds one key share, checks requests, returns a partial decryption",
     "The record, the proof, its own share", "K"],
    ["Issuer", "Signs credentials", "Who it issued to", "Which files are read"],
], [15, 37, 25, 23])
h2("Upload: nine steps")
table(["Step", "What happens", "Where"], [
    ["1 Start", "A random file ID is chosen", "Client"],
    ["2 Encrypt", "C = AES-256-GCM(K, N, F) with a random key K and nonce N", "Client"],
    ["3 Decision", "The stored LAJTS choice for this file-size class is read. Nothing is probed", "Client"],
    ["4A Split", "Reed-Solomon makes n shards; content IDs are computed locally", "Client"],
    ["4B Lock", "K is encrypted with TDH2 under the label L = SHA-256(file ID, policy ID, owner key)",
     "Client"],
    ["5 Upload", "All n shards are sent at once, one per failure domain", "Client to providers"],
    ["6 Record", "The record is built and signed with ECDSA", "Client"],
    ["7 Admit", "The node checks the signature, timestamp and validity proof, stores the record "
                "durably and returns a signed receipt. <b>The user stops waiting here</b>", "Node"],
    ["8 Batch", "The batch closes at B records or after the time limit", "Node, background"],
    ["9 Anchor", "A Merkle root is computed, the batch is replicated, the block hash is committed",
     "Node, background"],
], [14, 62, 24])
p("Steps 4A and 4B run side by side. Between steps 7 and 9 a record is protected by the owner's "
  "signature and the node's receipt, not yet by the chain.")
h2("The file record")
p("The record is the one small object (about 1 to 1.5 KB) that describes a stored file. It is "
  "public: nothing in it lets anyone rebuild K or the file. A reader needs only this record to "
  "start both branches of a read, and the same record is sent to the authorities.")
table(["Field", "Meaning"], [
    [c("file_id"), "Random 16-byte identifier chosen by the client"],
    [c("owner_pk"), "The owner's public key (P-256)"],
    [c("k, n"), "Storage threshold: n shards stored, any k rebuild the file"],
    [c("shards"), "For each shard: the endpoint that holds it and its CID"],
    [c("t, m, profile"), "Decryption threshold and the authority profile that holds the key"],
    [c("ek"), "E(K): the file key locked with TDH2 under the record's label (162 bytes)"],
    [c("nonce"), "The 96-bit AES-GCM nonce of the file"],
    [c("policy_id"), "SHA-256 of the access policy a reader must satisfy"],
    [c("size, ts"), "Ciphertext length and creation time"],
    [c("sig"), "The owner's ECDSA signature over all the fields above"],
], [22, 78])
h2("Authority profiles")
p("Each profile has its own public key, created once at setup and Shamir-shared among its "
  "members. An authority can belong to several profiles and holds one share for each.")
table(["Profile", "(t, m)", "Members", "Meaning"], [
    [c("2of3"), "(2, 3)", "a1, a2, a3", "Fastest; any 2 of 3 open K"],
    [c("3of5"), "(3, 5)", "a1 to a5", "Any 3 of 5 open K; lower compromise risk"],
    [c("4of7"), "(4, 7)", "a1 to a7", "Any 4 of 7 open K; the most cautious"],
], [15, 12, 22, 51])
h2("File-size classes")
p("LAJTS keeps one decision per size class, computed for a representative size, so an upload "
  "never has to search. The class is chosen from the size of the encrypted file.")
table(["Class", "Encrypted file size", "Decision computed for"], [
    ["small", "up to 256 KB", "128 KB"],
    ["medium", "256 KB to 2 MB", "1 MB"],
    ["large", "above 2 MB", "6 MB"],
], [20, 40, 40])
h2("Reading: two branches at once")
table(["Step", "What happens"], [
    ["1 Record", "The client gets the record and its Merkle proof, checks the proof against the "
                 "anchored root and checks the owner's signature"],
    ["2A Storage", "The client asks the k+1 fastest endpoints. Each shard is checked against its "
                   "content ID. A late or bad shard is replaced from a spare endpoint"],
    ["2B Authorities", "The client makes a one-time key and a proof bound to it, and sends the "
                       "record, policy, proof and nonce to all m authorities at once"],
    ["3 Stop early", "The client stops at the first k valid shards and the first t valid replies"],
    ["4 Rebuild K", "The t partial decryptions are combined on the device"],
    ["5 Decrypt", "F = AES-256-GCM decrypt. If the tag check fails the file is rejected"],
], [18, 82])
code("Read latency  =  T_record  +  max(T_shards, T_auth)  +  T_decode  +  T_AES")
h2("What each authority checks")
table(["#", "Check", "What it stops"], [
    ["1", "The owner's signature on the record is valid", "Forged or altered records"],
    ["2", "The label recomputed from the record matches the locked key, and its validity proof verifies",
     "Copying a locked key into another record"],
    ["3", "The policy sent with the request hashes to the policy ID in the record",
     "Swapping in an easier policy"],
    ["4", "The request is fresh and names this record", "Old or misdirected requests"],
    ["5", "The access proof satisfies the policy and is bound to the one-time key",
     "Readers without a credential; proofs moved to another key"],
], [5, 55, 40])
p("All five are local computation, so the authority branch stays one network round.")
h2("How LAJTS chooses")
p("LAJTS is a search over a list, not machine learning. For every allowed combination it "
  "computes four numbers from measured telemetry:")
table(["Quantity", "Meaning"], [
    ["A_s(k, n)", "Chance that at least k of the n shards can be reached"],
    ["A_a(t, m)", "Chance that at least t of the m authorities answer"],
    ["A_joint", "A_s multiplied by A_a. A read needs both"],
    ["R_c(t, m)", "Chance that t or more authorities are compromised"],
], [22, 78])
steps([
    "List every (k, n) the endpoint pool allows, one shard per failure domain, paired with every "
    "authority profile: (2,3), (3,5) and (4,7).",
    "Discard any pair where A_joint is below A_min, R_c is above R_max, or n/k is above O_max.",
    "For each survivor, pick the n fastest endpoints and predict the read latency. The storage "
    "wait is the <b>k-th fastest</b> of the k+1 endpoints asked; the authority wait is the "
    "<b>t-th fastest</b> of m.",
    "Choose the lowest predicted latency. On a tie, choose the lower storage overhead.",
    "Store one decision per file-size class and recompute when telemetry refreshes.",
])
p("Choosing both thresholds together matters because a fast storage setting may only pass the "
  "availability limit when paired with a stronger authority profile, and the slightly slower "
  "authority side is hidden inside the max(...). A method that fixes one side first cannot see "
  "that trade.")

# ════════════════════════════════════════════════════════════
h1("11. Running the evaluation")
p("Each runner starts its own isolated, emulated deployment in " + c("evaluation/run") +
  " and writes CSV and JSON files to " + c("evaluation/results") + ".")
note("Stop the main testbed first (Ctrl+C). The evaluation uses the same ports.", warn=True)
table(["Part", "Question", "Quick command", "Full command"], [
    ["C", "Do the security fixes hold?", c("python -m evaluation.part_c"), "same"],
    ["A", "Does LAJTS choose well?", c("python -m evaluation.part_a --quick"),
     c("python -m evaluation.part_a")],
    ["B", "What does each change contribute?", c("python -m evaluation.part_b --quick"),
     c("python -m evaluation.part_b")],
], [7, 27, 36, 30])
h3("Part A: strategies and conditions")
table(["ID", "Strategy"], [
    ["S1", "Fixed small configuration, (2,3) with (2,3)"],
    ["S2", "Fixed cautious configuration, (4,8) with (4,7)"],
    ["S3", "Independent selection: each side chosen on its own"],
    ["S4", "LAJTS with an average-latency predictor"],
    ["S5", "LAJTS as specified"],
    ["S6", "Oracle: every feasible configuration measured, best picked afterwards"],
], [10, 90])
p("Conditions: steady state, one slow storage provider, one storage provider down, one slow "
  "authority, and a telemetry refresh after conditions change. Reported: p50, p95 and p99 read "
  "latency, bytes downloaded, overhead, predictor error and regret against the oracle.")
h3("Useful options")
table(["Option", "Effect"], [
    [c("--runs N"), "Reads per cell (default 30)"],
    [c("--classes small,medium,large"), "Which file-size classes to run"],
    [c("--bw-scale X"), "Multiplies the emulated bandwidth to shorten a run"],
    [c("--oracle-max N"), "Part A: measure only the N best-predicted configurations"],
    [c("--conditions a,b"), "Part A: run only some conditions"],
], [38, 62])
p("The full Part A run uploads many configurations of a 6.7 MB file at 1 to 2 MB/s, so expect "
  "it to take a long time. Report the bandwidth scale you used.")
h2("Reading the results")
p("Each part writes a CSV file (for spreadsheets) and a JSON file with the same data to "
  + c("evaluation/results/") + ".")
table(["Column", "Meaning"], [
    [c("p50_ms, p95_ms, p99_ms"), "Read latency: the median, and the time 95% and 99% of "
                                  "reads finished within. Lower is better"],
    [c("predicted_ms"), "What LAJTS predicted for that configuration"],
    [c("predictor_error_pct"), "How far the prediction was from the measured median"],
    [c("regret_ms, regret_pct"), "Part A: how much slower a strategy was than the oracle (S6). "
                                 "0 means it picked the best configuration"],
    [c("meets_limits"), "Whether the configuration satisfies A_min, R_max and O_max"],
    [c("hedges, rs_decodes"), "How often a spare shard was requested, and how often a "
                              "Reed-Solomon decode was needed instead of plain joining"],
    [c("bytes_downloaded"), "Bytes received by the reader"],
    [c("t_record_ms, t_shards_ms, t_auth_ms"), "Part B: time to get the record, the storage "
                                               "branch and the authority branch"],
    [c("rounds"), "Part B: network rounds on the read path"],
    [c("vs_B0_pct"), "Part B: change in median read latency against the original pipeline B0"],
    [c("upload_to_receipt_ms"), "Part B: how long the user waits during an upload"],
    [c("result"), "Part C: PASS means the attack failed, as required"],
], [36, 64])
h3("What a good result looks like")
bullets([
    "<b>Part A:</b> LAJTS (S5) meets the limits in every condition and its regret is small. It "
    "should be faster than the fixed configurations S1 and S2, and in some cases faster than "
    "independent selection (S3). That last comparison is what supports the word <i>joint</i>.",
    "<b>Part B:</b> the median read latency goes down step by step from B0 to B4. B5 adds the "
    "security fixes; it may cost a little time, and that cost should be small.",
    "<b>Part C:</b> every row is PASS.",
])
note("Each step of Part B is only worth claiming if the results show a real difference. If a "
     "step shows no gain under the emulated network, say so in the thesis rather than claiming "
     "it.")

# ════════════════════════════════════════════════════════════
h1("12. Configuration")
p("Settings are read from a " + c(".env") + " file in the project folder. All are optional.")
table(["Setting", "Default", "Meaning"], [
    [c("REAL_PROVIDERS"), "auto", "auto uses providers with credentials; off stays emulated"],
    [c("FILEBASE_ACCESS_KEY / _SECRET_KEY / _BUCKET"), "empty",
     "The one Filebase account and bucket for shards and batches"],
    [c("FILEBASE_*_B / LEDGER_BLOCK_BUCKET"), "empty",
     "Old batch bucket, read only, for batches anchored before the one-bucket change"],
    [c("KUBO_LOCAL"), "auto", "auto starts the local Kubo node when ipfs is found; off never does"],
    [c("KUBO_BIN"), "empty", "Path to ipfs.exe if it is not on PATH or in tools/kubo/"],
    [c("KUBO_OFFLINE"), "true", "Keep the local node off the public IPFS network"],
    [c("KUBO_API_PORT"), "5001", "The local node's API port"],
    [c("KUBO_ENDPOINTS"), "empty", "name=url pairs for Kubo nodes on other machines"],
    [c("BATCH_MAX_RECORDS"), "10", "B: records that close a batch"],
    [c("BATCH_MAX_WAIT_S"), "15", "Delta: seconds after which a batch closes anyway"],
    [c("BATCH_REPLICAS"), "3", "Copies of each batch"],
    [c("LAJTS_A_MIN"), "0.994", "Minimum end-to-end availability"],
    [c("LAJTS_R_MAX"), "0.01", "Maximum compromise risk"],
    [c("LAJTS_O_MAX"), "2.0", "Maximum storage overhead n/k"],
    [c("LAJTS_Q"), "0.05", "Assumed chance one authority is compromised"],
    [c("FRESHNESS_WINDOW_S"), "60", "How old an access request may be"],
    [c("REPLAY_WINDOW_SECONDS"), "300", "How old a record's timestamp may be when the node admits it"],
    [c("TELEMETRY_REFRESH_S"), "30", "How often endpoints are measured"],
    [c("HEDGE_FACTOR"), "1.5", "A shard later than this times its predicted time is hedged"],
    [c("HEDGE_MIN_S"), "0.15", "The hedge timeout is never shorter than this"],
    [c("REQUEST_TIMEOUT"), "60", "Seconds before a storage or authority request is given up"],
    [c("CREDENTIAL_SCHEME"), "bbs", "bbs or ecdsa (set before the first setup)"],
    [c("FLASK_PORT / CLIENT_PORT"), "5000 / 5050", "Ports of the node and the client"],
], [34, 16, 50])
p("The emulated network speeds are in " + c("testbed_data/public.json") + " under each storage "
  "endpoint's " + c("net") + " entry. Edit them and restart the testbed to change the testbed.")

# ════════════════════════════════════════════════════════════
h1("13. Maintenance")
h2("Health check")
code("python verify_setup.py")
p("Checks configuration, the cryptographic stack, keys, chain integrity, the record index and "
  "which services are reachable. It changes nothing.")
h2("Unit tests")
code("python -m unittest discover -s tests")
h2("Resetting")
code("""
python wipe_all.py                 (dry run: shows what would be deleted)
python wipe_all.py --confirm       (deletes chain, records, emulated and local Kubo shards)
""")
table(["Extra flag", "Also deletes"], [
    [c("--wipe-clients"), "Client profiles, including owner keys and credentials"],
    [c("--wipe-keys"), "All testbed keys. Existing records become unreadable"],
    [c("--wipe-users"), "Dashboard accounts"],
    [c("--wipe-providers"), "Objects in your Filebase bucket (and the old batch bucket)"],
], [30, 70])
h2("Where data lives")
table(["Folder or file", "Contents", "Secret?"], [
    [c("testbed_data/public.json"), "The public directory: parties and public keys", "No"],
    [c("testbed_data/secrets/"), "Authority key shares, node key, issuer key, codes", "Yes"],
    [c("testbed_data/kubo/"), "The local Kubo node's repository: its shards and batches", "No"],
    [c("client_data/NAME/"), "One client profile: owner key, credentials, file list", "Yes"],
    [c("node_data/"), "Chain blocks, batches, node telemetry", "No"],
    [c("thesis_blockchain.db"), "Record index, mempool, dashboard accounts", "No keys"],
    [c("evaluation/results/"), "Evaluation output", "No"],
], [34, 50, 16])
p("The three data folders are excluded from git. Never commit " + c(".env") + " or the secrets folder.")

# ════════════════════════════════════════════════════════════
h1("14. Troubleshooting")
table(["Problem", "Cause and fix"], [
    ["Typing " + c("python") + " opens the Microsoft Store",
     "Python is not installed, or not on PATH. Install Python 3.12 with <b>Add python.exe to "
     "PATH</b> ticked, then open a new terminal"],
    ["running scripts is disabled on this system",
     "PowerShell blocks " + c("Activate.ps1") + ". Run " +
     c("Set-ExecutionPolicy -Scope CurrentUser RemoteSigned") + " once"],
    [c("'Remove-Item' is not recognized") + " or " + c("Activate.ps1") + " does nothing",
     "You are in Command Prompt, not PowerShell. Use the cmd commands in section 3, for "
     "example " + c(".venv\\Scripts\\activate.bat")],
    ["No module named flask (or another package)",
     "The virtual environment is not active, or was never installed. Activate it and run "
     + c("pip install -r requirements.txt")],
    ["The .venv stopped working after reinstalling Python",
     "Delete the " + c(".venv") + " folder and create it again (section 3)"],
    ["Local Kubo (IPFS) : failed", "See " + c("testbed_data/logs/kubo.log") + ". Usually port "
     "5001 is taken: set KUBO_API_PORT. The testbed keeps running without Kubo"],
    ["kubo-local is not running (health check)", "Start the testbed, or run "
     + c("python -m testbed.kubo") + " on its own"],
    ["testbed did not come up ... are the ports already in use?",
     "Another copy is still running, or another program uses port 5000 or 71xx/72xx. Stop the "
     "old testbed, or change FLASK_PORT and run setup again with --force"],
    ["public.json not found", "Run " + c("python -m testbed.setup")],
    ["node_key.pem does not match public.json", "The secrets folder and the directory are out of "
                                                "step. Run " + c("python -m testbed.setup --force")],
    ["no credential on this device satisfies the file's access policy",
     "Request a credential whose attributes match the policy, on the Access tab"],
    ["issuer refused: wrong enrolment code", "Use the code in testbed_data/secrets/enrol_code.txt"],
    ["node unreachable", "Start the testbed with " + c("python -m testbed.launch")],
    ["LAJTS found no usable configuration", "The endpoints are not reachable. Start the testbed, "
                                            "then run " + c("python client_cli.py telemetry")],
    ["record timestamp is ... old", "The clocks of client and node differ by more than 5 minutes"],
    ["stale request (check 4)", "The clocks of client and authority differ by more than 60 seconds"],
    ["Old files cannot be read after --force", "New keys were generated. Files locked under the "
                                               "old keys cannot be opened"],
    ["waitress is not installed", "Run " + c("pip install waitress") + ". Without it everything "
                                  "works but connections are not reused"],
    ["A provider shows a very long round-trip time", "It is slow from your location. LAJTS will "
                                                     "rank it last; this is expected"],
], [38, 62])
p("Each process writes a log to " + c("testbed_data/logs") + ". Look there first if a service "
  "fails to start.")

# ════════════════════════════════════════════════════════════
h1("15. Code map")
p("Where each part of the system lives, for anyone who wants to check or change the code.")
table(["Part", "File"], [
    ["Client: upload and read pipelines", c("client/pipeline.py")],
    ["Client: web page and command line", c("client_app.py") + ", " + c("client_cli.py")],
    ["Node: HTTP API and dashboard", c("app.py") + ", " + c("ui/templates/")],
    ["Admission, batching, Merkle anchoring", c("blockchain/blockchain.py") + ", "
     + c("blockchain/merkle.py")],
    ["Durable mempool and record index", c("database.py")],
    ["The file record, label, nonce and receipt", c("core/record.py")],
    ["The five authority checks", c("authority/checks.py")],
    ["Authority and issuer servers", c("authority/server.py") + ", " + c("issuer/server.py")],
    ["AES-256-GCM", c("security/encryption.py")],
    ["TDH2, Shamir sharing, DLEQ proofs", c("security/tdh2.py") + ", " + c("security/group.py")],
    ["One-time reader key, encrypted replies", c("security/reply_box.py")],
    ["Credentials and access proofs (BBS / ECDSA)", c("security/credentials.py")],
    ["Reed-Solomon and CIDs", c("storage/reed_solomon.py") + ", " + c("storage/cid.py")],
    ["Storage endpoints and failure domains", c("storage/endpoints.py") + ", "
     + c("storage/emulated_endpoint.py")],
    ["LAJTS formulas, predictor, selection", c("lajts/model.py") + ", " + c("lajts/selector.py")],
    ["Telemetry", c("lajts/telemetry.py")],
    ["Testbed setup and launch", c("testbed/setup.py") + ", " + c("testbed/launch.py")],
    ["The local Kubo (IPFS) node", c("testbed/kubo.py")],
    ["Evaluation Parts A, B and C", c("evaluation/part_a.py") + ", " + c("part_b.py") + ", "
     + c("part_c.py")],
    ["Settings", c("config.py") + ", " + c(".env")],
    ["Unit tests, health check, reset", c("tests/test_core.py") + ", " + c("verify_setup.py")
     + ", " + c("wipe_all.py")],
], [45, 55])

h1("16. Glossary")
table(["Term", "Meaning"], [
    ["K", "The secret 256-bit key that locks and unlocks one file"],
    ["Shard", "One of the n coded pieces of the encrypted file"],
    ["(k, n)", "Storage threshold: n shards are stored and any k rebuild the file"],
    ["(t, m)", "Decryption threshold: m authorities hold key shares and any t can help open K"],
    ["CID", "Content identifier: the IPFS fingerprint of a piece of data"],
    ["Failure domain", "Endpoints that would fail together, such as one company"],
    ["Authority", "One of the m servers holding a share of the decryption key"],
    ["Credential", "A digital pass signed by the issuer"],
    ["Policy", "The owner's rule for who may read a file"],
    ["Label", "Public text that ties a locked key to one file, policy and owner"],
    ["Record", "The small signed description of one stored file"],
    ["Batch", "A group of records stored together off-chain"],
    ["Merkle proof", "A few hashes that prove one record belongs to a batch"],
    ["Receipt", "The node's signed note that a record was accepted"],
    ["Telemetry", "Recent measurements of each endpoint's availability and speed"],
    ["LAJTS", "Latency-Aware Joint Threshold Selector: the planner"],
    ["Hedged request", "An extra request sent to a spare endpoint when one is late"],
    ["Emulated", "A local process standing in for a remote one, with injected delay"],
    ["Profile", "A ready-made (t, m) group of authorities with its own public key"],
    ["Size class", "small, medium or large; LAJTS keeps one decision for each"],
    ["Oracle", "The evaluation's reference: every configuration measured, best picked afterwards"],
    ["Virtual environment", "The project's private copy of Python packages, in the .venv folder"],
], [22, 78])


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(GREY)
    if doc.page > 1:
        canvas.drawString(20 * mm, 11 * mm, "Low-Latency Adaptive Off-Chain Storage - User Guide")
        canvas.drawRightString(A4[0] - 20 * mm, 11 * mm, f"Page {doc.page}")
        canvas.setStrokeColor(RULE)
        canvas.line(20 * mm, 14.5 * mm, A4[0] - 20 * mm, 14.5 * mm)
    canvas.restoreState()


doc = SimpleDocTemplate(OUT, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                        topMargin=18 * mm, bottomMargin=20 * mm,
                        title="Low-Latency Adaptive Off-Chain Storage - User Guide",
                        author="Thesis prototype")
doc.build(story, onFirstPage=footer, onLaterPages=footer)
print(f"Wrote {OUT}")
