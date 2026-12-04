"""
Builds docs/Pipeline_Changes_and_New_Pipeline.pdf:

  Part 1  the problems in the original pipeline ("Updated End-to-End
          Research Pipeline") and how the new pipeline fixes each one
  Part 2  the new pipeline drawn in the same style as the original:
          algorithm stack, upload, retrieval, authority checks, LAJTS

    python docs/build_pipeline_changes.py

Only WinAnsi characters are used in the text, because the built-in PDF
fonts have no glyphs for symbols such as arrows or >=.
"""

import os

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (CondPageBreak, Flowable, KeepTogether, PageBreak, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "Pipeline_Changes_and_New_Pipeline.pdf")

# ── palette ─────────────────────────────────────────────────
NAVY = colors.HexColor("#12233f")
BLUE = colors.HexColor("#1d5fd1")
GREY = colors.HexColor("#5a6578")
LIGHT = colors.HexColor("#eef2f8")
RULE = colors.HexColor("#c9d2e0")
RED = colors.HexColor("#c0392b")
RED_BG = colors.HexColor("#fdecea")

KINDS = {
    #          fill                       border                     tag text     tag colour
    "same":    (colors.HexColor("#f3f5f9"), colors.HexColor("#8a96aa"), "",          "#5a6578"),
    "changed": (colors.HexColor("#fff4dc"), colors.HexColor("#d99a00"), "CHANGED",   "#a86f00"),
    "new":     (colors.HexColor("#e5f5eb"), colors.HexColor("#2e9e5b"), "NEW",       "#1f7a44"),
}
CAT_COLOURS = {"Security": "#c0392b", "Latency": "#1d5fd1",
               "Integrity": "#7d3cc0", "LAJTS & evaluation": "#1f7a44"}

base = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=base["Normal"], fontName="Helvetica", fontSize=10,
                      leading=14.5, textColor=colors.HexColor("#1c2430"), spaceAfter=6)
H1 = ParagraphStyle("h1", parent=BODY, fontName="Helvetica-Bold", fontSize=17, leading=21,
                    textColor=NAVY, spaceBefore=2, spaceAfter=6)
H2 = ParagraphStyle("h2", parent=BODY, fontName="Helvetica-Bold", fontSize=12.5, leading=16,
                    textColor=BLUE, spaceBefore=10, spaceAfter=5)
SUBTITLE = ParagraphStyle("subtitle", parent=BODY, fontName="Helvetica-Oblique", fontSize=10,
                          textColor=GREY, spaceAfter=8)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=9, leading=12, spaceAfter=0)
CELLB = ParagraphStyle("cellb", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white)
LABEL = ParagraphStyle("label", parent=CELL, fontName="Helvetica-Bold", textColor=GREY,
                       fontSize=8.3)
BOX = ParagraphStyle("box", parent=BODY, fontSize=8.3, leading=10.6, spaceAfter=0)
MONO = ParagraphStyle("mono", parent=BODY, fontName="Courier", fontSize=9, leading=12.5,
                      spaceAfter=0)
TITLE = ParagraphStyle("title", parent=BODY, fontName="Helvetica-Bold", fontSize=25,
                       leading=30, textColor=NAVY, alignment=TA_CENTER, spaceAfter=10)
CENTER = ParagraphStyle("center", parent=BODY, fontSize=12, leading=16, textColor=GREY,
                        alignment=TA_CENTER)
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=14, bulletIndent=3, spaceAfter=3)
STEP = ParagraphStyle("step", parent=BODY, leftIndent=18, spaceAfter=4)

WIDTH = A4[0] - 36 * mm
story = []


# ── text helpers ────────────────────────────────────────────
def p(text, style=BODY):
    story.append(Paragraph(text, style))


def h1(text, subtitle=None):
    story.append(Paragraph(text, H1))
    line = Table([[""]], colWidths=[WIDTH], rowHeights=[2])
    line.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 1.2, BLUE)]))
    story.append(line)
    if subtitle:
        story.append(Paragraph(subtitle, SUBTITLE))
    else:
        story.append(Spacer(1, 5))


def h2(text):
    story.append(Paragraph(text, H2))


def bullets(items):
    for item in items:
        story.append(Paragraph(item, BULLET, bulletText="•"))
    story.append(Spacer(1, 3))


def steps(items):
    for i, item in enumerate(items, 1):
        story.append(Paragraph(item, STEP, bulletText=f"{i}."))
    story.append(Spacer(1, 3))


def mono(text):
    # Paragraphs collapse runs of spaces, so keep the alignment with non-breaking spaces.
    return f'<font face="Courier" size="8.8">{text.replace("  ", "&nbsp;&nbsp;")}</font>'


def boxed(paragraphs, fill=LIGHT, border=BLUE, width=WIDTH):
    t = Table([[paragraphs]], colWidths=[width])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), fill), ("LINEBEFORE", (0, 0), (0, -1), 3, border),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    return t


def note(text, fill=LIGHT, border=BLUE):
    story.append(boxed(Paragraph(text, CELL), fill, border))
    story.append(Spacer(1, 8))


def table(header, rows, widths, status_col=None):
    data = [[Paragraph(c, CELLB) for c in header]]
    data += [[Paragraph(str(c), CELL) for c in row] for row in rows]
    total = float(sum(widths))
    t = Table(data, colWidths=[WIDTH * w / total for w in widths], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
        ("GRID", (0, 0), (-1, -1), 0.4, RULE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
    if status_col is not None:
        for r, row in enumerate(rows, 1):
            key = row[status_col].split()[0].lower()
            if key in ("changed", "new"):
                style.append(("BACKGROUND", (status_col, r), (status_col, r), KINDS[key][0]))
    t.setStyle(TableStyle(style))
    story.append(t)
    story.append(Spacer(1, 9))


# ── flowchart drawing ───────────────────────────────────────
class Node:
    def __init__(self, title, body, kind="same", highlight=False, dashed=False, extra=""):
        self.title, self.body, self.kind = title, body, kind
        self.highlight, self.dashed, self.extra = highlight, dashed, extra

    def markup(self) -> str:
        tag, colour = KINDS[self.kind][2], KINDS[self.kind][3]
        head = f"<b>{self.title}</b>"
        if tag:
            head += f'  <font size="6.4" color="{colour}"><b>{tag}</b></font>'
        if self.extra:
            head += f'  <font size="6.4" color="#1d5fd1"><b>{self.extra}</b></font>'
        return f"{head}<br/>{self.body}"


class FlowChart(Flowable):
    """
    Rows of one or two boxes joined by arrows. One box fans out to two,
    two run side by side, two merge back into one. `dividers` maps a gap
    index (between row i and row i+1) to a label drawn across the page.
    """
    PAD = 5

    def __init__(self, rows, width, single_frac=0.66, gap=6.5 * mm, col_gap=9 * mm,
                 dividers=None, branch_labels=None):
        super().__init__()
        self.rows, self.W = rows, width
        self.single_frac, self.gap, self.col_gap = single_frac, gap, col_gap
        self.dividers = dividers or {}
        self.branch_labels = branch_labels or {}

    def _layout(self):
        self.items, self.heights = [], []
        for row in self.rows:
            if len(row) == 1:
                w = self.W * self.single_frac
                xs = [(self.W - w) / 2]
            else:
                w = (self.W - self.col_gap) / 2
                xs = [0, w + self.col_gap]
            placed, h = [], 0
            for node, x in zip(row, xs):
                if node is None:
                    placed.append(None)
                    continue
                para = Paragraph(node.markup(), BOX)
                _, ph = para.wrap(w - 2 * self.PAD, 2000)
                placed.append((node, x, w, para, ph))
                h = max(h, ph + 2 * self.PAD)
            self.items.append(placed)
            self.heights.append(h)
        self.gaps = [(self.gap * 2.1 if i in self.dividers else self.gap)
                     for i in range(len(self.rows) - 1)]
        self.height = sum(self.heights) + sum(self.gaps)

    def wrap(self, aw, ah):
        self._layout()
        return self.W, self.height

    def _arrow(self, pts, dashed=False, head=True):
        c = self.canv
        c.saveState()
        c.setStrokeColor(colors.HexColor("#56627a"))
        c.setFillColor(colors.HexColor("#56627a"))
        c.setLineWidth(1)
        if dashed:
            c.setDash(3, 2)
        x_end, y_end = pts[-1]
        draw = list(pts[:-1]) + [(x_end, y_end + (5 if head else 0))]
        path = c.beginPath()
        path.moveTo(*draw[0])
        for pt in draw[1:]:
            path.lineTo(*pt)
        c.drawPath(path, stroke=1, fill=0)
        c.setDash()
        if head:
            tri = c.beginPath()
            tri.moveTo(x_end, y_end)
            tri.lineTo(x_end - 3.2, y_end + 6)
            tri.lineTo(x_end + 3.2, y_end + 6)
            tri.close()
            c.drawPath(tri, stroke=0, fill=1)
        c.restoreState()

    def draw(self):
        c = self.canv
        y = self.height
        tops, bottoms = [], []
        for i, (placed, h) in enumerate(zip(self.items, self.heights)):
            top, bot = y, y - h
            tops.append(top)
            bottoms.append(bot)
            for item in placed:
                if not item:
                    continue
                node, x, w, para, ph = item
                fill, border = KINDS[node.kind][0], KINDS[node.kind][1]
                c.saveState()
                c.setFillColor(colors.white if node.dashed else fill)
                c.setStrokeColor(BLUE if node.highlight else border)
                c.setLineWidth(2.2 if node.highlight else 1)
                if node.dashed:
                    c.setDash(4, 2.5)
                c.roundRect(x, bot, w, h, 5, stroke=1, fill=1)
                c.restoreState()
                para.drawOn(c, x + self.PAD, top - self.PAD - ph)
            if i < len(self.gaps):
                y = bot - self.gaps[i]

        for i in range(len(self.items) - 1):
            src = [it[1] + it[2] / 2 for it in self.items[i] if it]
            dst = [(it[1] + it[2] / 2, it[0]) for it in self.items[i + 1] if it]
            yb, yt = bottoms[i], tops[i + 1]
            mid = (yb + yt) / 2
            if i in self.dividers:
                c.saveState()
                c.setStrokeColor(colors.HexColor("#9aa6ba"))
                c.setDash(2, 3)
                c.line(0, mid, self.W, mid)
                c.setDash()
                c.setFont("Helvetica-Oblique", 7.5)
                c.setFillColor(GREY)
                c.drawString(2, mid + 3, self.dividers[i])
                c.restoreState()
                mid = yb - 4
            dashed = any(node.dashed for _, node in dst)
            if len(src) == len(dst):
                for xa, (xb, _) in zip(src, dst):
                    self._arrow([(xa, yb), (xa, mid), (xb, mid), (xb, yt)], dashed)
            elif len(src) == 1:
                for xb, _ in dst:
                    self._arrow([(src[0], yb), (src[0], mid), (xb, mid), (xb, yt)], dashed)
            else:
                for j, xa in enumerate(src):
                    self._arrow([(xa, yb), (xa, mid), (dst[0][0], mid), (dst[0][0], yt)],
                                dashed, head=(j == 0))
            label = self.branch_labels.get(i)
            if label:
                c.saveState()
                c.setFont("Helvetica-Bold", 7.5)
                tw = c.stringWidth(label, "Helvetica-Bold", 7.5)
                lx = self.W / 2 + 7
                c.setFillColor(colors.white)
                c.rect(lx - 2, mid + 1.5, tw + 4, 8.5, stroke=0, fill=1)
                c.setFillColor(BLUE)
                c.drawString(lx, mid + 3.5, label)
                c.restoreState()


class Legend(Flowable):
    def __init__(self, width):
        super().__init__()
        self.W = width

    def wrap(self, aw, ah):
        return self.W, 9 * mm

    def draw(self):
        c = self.canv
        x = 0
        items = [("same", "Unchanged from the original pipeline", False, False),
                 ("changed", "Changed", False, False),
                 ("new", "New in this pipeline", False, False),
                 ("same", "Background step", True, False),
                 ("same", "User's wait ends here", False, True)]
        for kind, text, dashed, highlight in items:
            c.saveState()
            c.setFillColor(colors.white if dashed else KINDS[kind][0])
            c.setStrokeColor(BLUE if highlight else KINDS[kind][1])
            c.setLineWidth(2 if highlight else 1)
            if dashed:
                c.setDash(3, 2)
            c.roundRect(x, 9, 14, 9, 2, stroke=1, fill=1)
            c.restoreState()
            c.setFont("Helvetica", 7.6)
            c.setFillColor(colors.HexColor("#1c2430"))
            c.drawString(x + 18, 11, text)
            x += 18 + c.stringWidth(text, "Helvetica", 7.6) + 14


class Timeline(Flowable):
    """Illustrative critical path of a read: sequential blocks, a fork, a merge."""

    LANE = 8.5 * mm

    def __init__(self, width, label, before, top, bottom, after, unit, note_text):
        super().__init__()
        self.W, self.label = width, label
        self.before, self.top, self.bottom, self.after = before, top, bottom, after
        self.unit, self.note_text = unit, note_text

    def wrap(self, aw, ah):
        return self.W, 2 * self.LANE + 18 * mm

    def _block(self, x, y, w, h, text, fill, border):
        c = self.canv
        c.saveState()
        c.setFillColor(fill)
        c.setStrokeColor(border)
        c.roundRect(x, y, w, h, 2.5, stroke=1, fill=1)
        c.setFillColor(colors.HexColor("#1c2430"))
        c.setFont("Helvetica", 6.6)
        lines = text.split("\n")
        start = y + h / 2 + (len(lines) - 1) * 3.6 - 2.3
        for k, line in enumerate(lines):
            c.drawCentredString(x + w / 2, start - k * 7.2, line)
        c.restoreState()

    def draw(self):
        c = self.canv
        label_w = 24 * mm
        cy = self.LANE + 12 * mm
        c.setFont("Helvetica-Bold", 8.5)
        c.setFillColor(NAVY)
        c.drawString(0, cy + 2, self.label)
        x = label_w
        seq_h = 8 * mm
        red = (RED_BG, RED)
        for text, length, kind in self.before:
            fill, border = red if kind == "bad" else (KINDS["same"][0], KINDS["same"][1])
            self._block(x, cy - seq_h / 2, length * self.unit - 1.5, seq_h, text, fill, border)
            x += length * self.unit
        fork = x
        ends = []
        for lane, row in ((cy + 0.6 * mm, self.top), (cy - self.LANE - 0.6 * mm, self.bottom)):
            xx = fork
            for text, length, kind in row:
                fill, border = red if kind == "bad" else (KINDS[kind][0], KINDS[kind][1])
                self._block(xx, lane, length * self.unit - 1.5, self.LANE, text, fill, border)
                xx += length * self.unit
            ends.append(xx)
        merge = max(ends)
        c.saveState()
        c.setStrokeColor(GREY)
        c.setDash(2, 2)
        for e in ends:
            if e < merge - 1:
                c.line(e, cy + (0.6 * mm + self.LANE / 2 if e == ends[0] else
                                -0.6 * mm - self.LANE / 2), merge,
                       cy + (0.6 * mm + self.LANE / 2 if e == ends[0] else
                             -0.6 * mm - self.LANE / 2))
        c.restoreState()
        x = merge
        for text, length, kind in self.after:
            self._block(x, cy - seq_h / 2, length * self.unit - 1.5, seq_h, text,
                        KINDS["same"][0], KINDS["same"][1])
            x += length * self.unit
        # total wait bar
        c.saveState()
        c.setStrokeColor(BLUE)
        c.setLineWidth(1.3)
        yb = 6 * mm
        c.line(label_w, yb, x - 1.5, yb)
        c.line(label_w, yb - 2, label_w, yb + 2)
        c.line(x - 1.5, yb - 2, x - 1.5, yb + 2)
        c.setFont("Helvetica-Oblique", 7.3)
        c.setFillColor(BLUE)
        c.drawString(label_w, yb - 9.5, self.note_text)
        c.restoreState()


# ── page decoration ─────────────────────────────────────────
def footer(canvas, doc):
    if doc.page == 1:
        return
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(GREY)
    canvas.drawString(18 * mm, 11 * mm,
                      "From the original pipeline to Revision 3 - problems fixed and the new pipeline")
    canvas.drawRightString(A4[0] - 18 * mm, 11 * mm, f"Page {doc.page}")
    canvas.setStrokeColor(RULE)
    canvas.line(18 * mm, 14.5 * mm, A4[0] - 18 * mm, 14.5 * mm)
    canvas.restoreState()


# ════════════════════════════════════════════════════════════
# Cover
# ════════════════════════════════════════════════════════════
story.append(Spacer(1, 45 * mm))
story.append(Paragraph("From the Original Pipeline<br/>to Revision 3", TITLE))
story.append(Paragraph("The problems the new pipeline fixes, and the new pipeline drawn in full",
                       CENTER))
story.append(Spacer(1, 18 * mm))
cover_rows = [
    ["Original pipeline", "<i>Updated End-to-End Research Pipeline</i> (4 pages): your proposal"],
    ["New pipeline", "<i>Final Thesis Pipeline: Low-Latency Adaptive Off-Chain Storage "
                     "(Revision 3)</i>, as implemented in the prototype"],
]
t = Table([[Paragraph(f"<b>{a}</b>", CELL), Paragraph(b, CELL)] for a, b in cover_rows],
          colWidths=[WIDTH * 0.27, WIDTH * 0.73])
t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                       ("GRID", (0, 0), (-1, -1), 0.4, RULE),
                       ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6),
                       ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
story.append(t)
story.append(Spacer(1, 12 * mm))
story.append(boxed([
    Paragraph("<b>What stayed the same.</b> The research question and LAJTS itself: the four "
              "formulas, the constraints and the objective. AES-256-GCM, systematic "
              "Reed-Solomon, locally computed CIDs, Shamir-shared authority keys prepared at "
              "setup, the BBS proof, parallel branches that stop at the first k shards and the "
              "first t replies, and dual-trigger batching are all kept.", CELL),
    Spacer(1, 5),
    Paragraph("<b>What changed.</b> Fourteen problems are fixed: five in security, four in "
              "latency, two in integrity and durability, and three in LAJTS and its evaluation. "
              "Nothing was thrown away. Two pieces were merged into others: the separate manifest "
              "and key object (now one record), and the separate ZK verification stage (now "
              "inside each authority request).", CELL),
]))
story.append(Spacer(1, 25 * mm))
story.append(Paragraph("Part 1 - Problems and fixes &nbsp;&nbsp;|&nbsp;&nbsp; "
                       "Part 2 - The new pipeline", CENTER))
story.append(PageBreak())

# ════════════════════════════════════════════════════════════
# PART 1
# ════════════════════════════════════════════════════════════
h1("Part 1 - Problems in the original pipeline",
   "Each problem is described as a concrete failure, followed by the fix and why it works.")

PROBLEMS = [
    # (category, title, original, what goes wrong, fix, evidence)
    ("Security", "The encrypted key could be copied into another record",
     "Threshold ElGamal protects only K. The key object holds the encrypted K and the profile ID "
     "(t,m). Nothing ties the encrypted key to a file, a policy or an owner, and the authorities "
     "only see the encrypted key and a proof.",
     "Mallory reads Alice's public record, copies E(K) into a record of her own with a policy "
     "Mallory satisfies, and sends a valid proof for that policy. The authorities decrypt and "
     "return K. Alice's shards are public ciphertext, so Mallory reads Alice's file. The access "
     "control can be bypassed by anyone.",
     "Labelled threshold encryption (TDH2). K is encrypted under a label L = SHA-256(fileID, "
     "policyID, owner public key), with a validity proof that covers the label and can only be "
     "made by whoever knew the encryption randomness. Each request carries the whole signed "
     "record; every authority recomputes L and checks the proof first. The node checks it at "
     "admission too.",
     "Part C attacks 1 and 2: every authority rejects the copied key at the label check, and a "
     "one-byte change to E(K) fails the validity proof."),
    ("Security", "One dishonest authority could collect the key",
     "The reader sends the same access proof to all m authorities, and each authority returns "
     "its partial decryption as it is.",
     "A dishonest authority forwards the reader's request to the other authorities, receives "
     "their partial decryptions and combines t of them into K. The promise that fewer than t "
     "authorities learn nothing is broken by one.",
     "The reader makes a one-time key pair per request and puts the public half in the nonce. "
     "The BBS proof is bound to that nonce, and each authority encrypts its reply to the "
     "one-time key. A replayed request still names the reader's key, so the replies are useless "
     "to anyone else, and swapping in another key makes the proof fail.",
     "Part C attack 3: replayed replies arrive but cannot be opened; swapping the one-time key "
     "is rejected by every authority at check 5."),
    ("Security", "A \"valid\" partial decryption was never defined",
     "Retrieval says to combine the first t <i>valid</i> partial decryptions, but not how a "
     "reader tells a valid reply from an invalid one.",
     "A faulty or malicious authority returns a wrong partial decryption. Combined with the "
     "others it produces a wrong K, the read fails, and the reader cannot tell which authority "
     "caused it.",
     "Each partial decryption comes with a DLEQ (Chaum-Pedersen) proof that the authority used "
     "its real key share. The reader discards replies whose proof fails and uses the others.",
     "Part C attack 5: a lying authority's reply fails its DLEQ check and the file is still "
     "recovered from the remaining authorities."),
    ("Security", "Nobody said who is allowed to see the key",
     "The pipeline does not say where encryption and decryption run. In the prototype, one Flask "
     "server did everything.",
     "If the server rebuilds K and decrypts, one machine sees every key and every file. "
     "Threshold decryption then protects nothing.",
     "A fixed trust rule: K and the plain file exist only on the user's device. A separate client "
     "program encrypts, splits and locks K before anything leaves the device, and on reading "
     "rebuilds K and decrypts. The node only handles public records and ciphertext; it has no "
     "upload or download route at all.",
     "Enforced by the code structure: client/pipeline.py versus app.py."),
    ("Security", "The authority-side checks were not specified",
     "The pipeline says only: if the ZK proof is valid, query the m authorities. It says nothing "
     "about binding the request to a file, about freshness, or about which policy is checked.",
     "An old captured request can be replayed later; a proof made for one file can be reused for "
     "another; an easier policy can be presented in place of the owner's.",
     "Five local checks at every authority: (1) the owner's signature on the record, (2) the "
     "label and validity proof, (3) the policy hashes to the policyID in the record, (4) the "
     "nonce is fresh and names this record, (5) the proof satisfies the policy and is bound to "
     "the nonce. All five are local, so the branch stays one network round.",
     "Part C attack 4: a request with an old timestamp is rejected at check 4."),
    ("Latency", "Hidden sequential fetches before the parallel branches",
     "Retrieval step 1 reads the anchor, fetches the batch or file record, then reads the "
     "manifest; the encrypted key is a separate object referenced from the record. The pipeline "
     "claims shard fetching \"starts immediately\".",
     "Three or four dependent network rounds (batch, manifest, key object) must finish before "
     "either branch can start. The claim that the wait is the slower branch is not true, and the "
     "latency formula leaves this time out.",
     "One self-contained record of about 1 to 1.5 KB holds the shard CIDs, endpoints, (k,n), "
     "(t,m), E(K) and the nonce. A full node reads it from its local index with no network "
     "request; a light client makes one request. The latency formula now includes T_record. "
     "The upload also stores two fewer objects.",
     "Part B, B0 versus B1: the separate metadata fetches are the largest single cost removed."),
    ("Latency", "The ZK check was a separate stage before the authorities",
     "Step 2B runs the ZK authorisation, and step 3B queries the authorities only if the proof is "
     "valid, giving T_ZK + T_auth. Who performs the first check is not stated.",
     "An extra sequential round sits on the critical path, and whoever checks the proof is a "
     "trusted middleman the authorities have to rely on.",
     "The proof travels inside each authority's single request and each authority checks it "
     "itself. The authority branch is one round, and no middleman is trusted.",
     "Part B, B2 versus B3: one dependent round removed."),
    ("Latency", "Asking all n storage endpoints",
     "Requests go to all n selected endpoints and the reader stops waiting at the first k.",
     "The n - k extra transfers compete for the reader's own link, so the first k arrive later. "
     "Parity shards often arrive among the first k, forcing a Reed-Solomon decode, and nothing "
     "handles one very slow endpoint.",
     "Ask the k + 1 fastest endpoints, data shards first. If a shard is later than a hedge "
     "timeout, ask one spare endpoint; cancel the rest once k valid shards have arrived. When "
     "the k data shards win, decoding is just joining them.",
     "Part B, B1 versus B2, and the hedging counts reported in Part A."),
    ("Latency", "The end of the upload wait was not defined",
     "The upload flow runs from the file record through the mempool, batching and anchoring "
     "without saying when the user is done.",
     "Either the user waits through the batching delay (up to Delta), or the user is told nothing "
     "and has no proof that the record was accepted.",
     "The node checks the record and returns a signed receipt at mempool admission. The user's "
     "wait ends there; batching and anchoring run in the background. The time a record relies "
     "only on the signature and receipt is bounded by Delta.",
     "Upload-to-receipt latency is measured separately in Part B."),
    ("Integrity", "The block hash did not commit to the batch contents",
     "The anchor commits BatchCID, previous hash, timestamp and a block hash, without saying "
     "what the block hash covers, and offers no way to prove one record.",
     "The chain may not actually bind the off-chain batch, and to check that one record belongs "
     "to a batch a reader must download the whole batch.",
     "blockHash = SHA-256(prevHash, BatchCID, MerkleRoot, timestamp, validator). The Merkle root "
     "commits to every record hash in the batch, and each record is served with a short Merkle "
     "proof that a reader checks against the block header it holds.",
     "Part C attack 7: an altered record fails its Merkle proof against the anchored root."),
    ("Integrity", "Mempool durability was not stated",
     "Validated records accumulate in a mempool, with no statement about persistence.",
     "If the node crashes after telling the user the record was accepted, the record is lost "
     "while the user believes it is stored.",
     "The record is written to disk before the receipt is sent. After a restart the node "
     "reconciles its index with the stored batches.",
     "database.py writes with synchronous=FULL before the receipt is signed."),
    ("LAJTS & evaluation", "The latency predictor was not specified",
     "Selection step 3 says only: estimate access latency from recent telemetry.",
     "An average-based estimate does not match a pipeline that stops at the k-th shard and the "
     "t-th reply, so LAJTS can rank configurations in the wrong order.",
     "Each endpoint's shard time is T_e = RTT_e + (|C| / k) / BW_e. The storage wait is the k-th "
     "fastest of the k + 1 endpoints asked; the authority wait is the t-th fastest of m. One "
     "decision is kept per file-size class.",
     "Part A, S4 (average predictor) versus S5 (k-th fastest), plus predictor error."),
    ("LAJTS & evaluation", "LAJTS had almost nothing to choose between",
     "The storage pool was Filebase, Pinata and one Kubo node: three failure domains. Two "
     "accounts at one provider were treated as independent.",
     "Only a handful of (k,n) pairs exist; with k = 2 and n = 3, asking k + 1 is asking all of "
     "them, so hedging shows no gain. An examiner could call LAJTS a lookup table, and counting "
     "two accounts as independent overstates availability.",
     "At least 8 storage endpoints and 7 authorities with profiles (2,3), (3,5) and (4,7). Each "
     "failure domain holds at most one shard, and LAJTS also chooses which endpoints to use. "
     "The worked example shows a case where the joint choice beats choosing separately.",
     "The prototype searches about 135 configurations per size class; tests reproduce the "
     "worked example."),
    ("LAJTS & evaluation", "LAJTS itself was never evaluated",
     "No evaluation plan.",
     "Nothing shows that LAJTS chooses well, which is the claimed contribution.",
     "Part A: six strategies (two fixed configurations, independent selection, LAJTS with an "
     "average predictor, LAJTS, and an oracle) under five conditions, with regret against the "
     "oracle. Part B: an ablation B0 to B5. Part C: seven attacks that must fail.",
     "evaluation/part_a.py, part_b.py and part_c.py."),
]

SHORT_FIX = [
    "Labelled threshold encryption (TDH2)",
    "One-time reader key; replies encrypted to it",
    "A DLEQ proof with every partial decryption",
    "Trust rule: K and the plain file only on the client",
    "Five local checks at every authority",
    "One self-contained record; local lookup or one round",
    "Proof inside each authority request",
    "Ask the k + 1 fastest endpoints; hedge late shards",
    "Signed receipt at mempool admission",
    "Merkle root inside the block hash; per-record proofs",
    "Record written to disk before the receipt",
    "k-th / t-th fastest predictor, one decision per size class",
    "8+ endpoints, 7 authorities, failure domains, endpoint choice",
    "Evaluation Parts A, B and C",
]
assert len(SHORT_FIX) == len(PROBLEMS)

h2("Summary")
table(["#", "Problem in the original pipeline", "Area", "Fixed by"], [
    [str(i), title, f'<font color="{CAT_COLOURS[cat]}"><b>{cat}</b></font>', SHORT_FIX[i - 1]]
    for i, (cat, title, _o, _w, _f, _e) in enumerate(PROBLEMS, 1)
], [5, 40, 15, 40])

for i, (cat, title, original, wrong, fix, evidence) in enumerate(PROBLEMS, 1):
    colour = colors.HexColor(CAT_COLOURS[cat])
    head = Paragraph(f'<font color="white"><b>Problem {i}. {title}</b></font>'
                     f'<font color="white" size="7.5">&nbsp;&nbsp;&nbsp;{cat.upper()}</font>', CELL)
    rows = [[head, ""],
            [Paragraph("In the original", LABEL), Paragraph(original, CELL)],
            [Paragraph("What goes wrong", LABEL), Paragraph(wrong, CELL)],
            [Paragraph("Fix in the new pipeline", LABEL), Paragraph(fix, CELL)],
            [Paragraph("Evidence", LABEL), Paragraph(f"<i>{evidence}</i>", CELL)]]
    card = Table(rows, colWidths=[WIDTH * 0.2, WIDTH * 0.8])
    card.setStyle(TableStyle([
        ("SPAN", (0, 0), (1, 0)), ("BACKGROUND", (0, 0), (-1, 0), colour),
        ("BACKGROUND", (0, 2), (-1, 2), RED_BG),
        ("BACKGROUND", (0, 3), (-1, 3), KINDS["new"][0]),
        ("BOX", (0, 0), (-1, -1), 0.6, colour), ("LINEBELOW", (0, 1), (-1, -2), 0.3, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(KeepTogether([card, Spacer(1, 9)]))

# ── critical path before and after ──────────────────────────
story.append(CondPageBreak(120 * mm))
h1("The read critical path, before and after",
   "Illustrative block lengths, not measurements. Red blocks are the sequential stages the new "
   "pipeline removes.")
unit = (WIDTH - 24 * mm) / 7.3
story.append(Timeline(
    WIDTH, "Original",
    before=[("Fetch\nbatch", 1, "bad"), ("Fetch\nmanifest", 1, "bad"), ("Fetch key\nobject", 1, "bad")],
    top=[("First k of n shards (all n asked)", 3, "same")],
    bottom=[("ZK check\nstage", 0.9, "bad"), ("First t of m\nauthorities", 1.4, "same")],
    after=[("RS decode", 0.7, "same"), ("AES", 0.5, "same")],
    unit=unit, note_text="What the user waits for: three sequential fetches, then the slower "
                         "branch, then decoding"))
story.append(Spacer(1, 4))
story.append(Timeline(
    WIDTH, "Revision 3",
    before=[("Get record\n+ proof", 1, "changed")],
    top=[("k-th of k+1 fastest shards\n(hedged)", 2.6, "changed")],
    bottom=[("t-th of m authorities\n(5 checks inside)", 1.6, "changed")],
    after=[("Join", 0.5, "same"), ("AES", 0.5, "same")],
    unit=unit, note_text="What the user waits for: one record lookup (none on a full node), "
                         "then the slower branch"))
story.append(Spacer(1, 6))
table(["", "Original", "Revision 3"], [
    ["Read latency", mono("max(T_first-k-shards, T_ZK + T_first-t-auth) + T_decode + T_AES"),
     mono("T_record + max(T_shards, T_auth) + T_decode + T_AES")],
    ["Fetches before the branches", "3 to 4, in sequence", "0 (full node) or 1 (light client)"],
    ["Rounds in the authority branch", "2 (ZK check, then authorities)", "1"],
    ["Shard requests", "n", "k + 1, plus a hedge only when one is late"],
    ["Decoding", "Often a Reed-Solomon decode", "Usually plain joining of the k data shards"],
    ["Upload objects per file", "Shards + manifest + key object + record", "Shards + record"],
    ["User's upload wait ends", "Not defined", "At the node's signed receipt"],
], [24, 38, 38])
note("In the original formula T_record was missing, so the predicted latency understated what a "
     "reader actually waits for. The new formula counts it honestly: about zero on a full node, "
     "one round on a light client.")

# ════════════════════════════════════════════════════════════
# PART 2
# ════════════════════════════════════════════════════════════
story.append(PageBreak())
h1("Part 2 - The new pipeline",
   "Journal-oriented architecture with latency as a first-class design objective, drawn in the "
   "same layout as the original.")
p("<b>Research focus</b> (unchanged): jointly select the storage recovery threshold (k,n) and "
  "the distributed decryption threshold (t,m) so that availability and security targets are met "
  "with the lowest predicted access latency. LAJTS now also chooses which n endpoints to use.")
h2("Final algorithm stack")
table(["Step", "Algorithm / method", "Role", "Status"], [
    ["File encryption", "AES-256-GCM", "Encrypts the file with a random key K; detects tampering",
     "Unchanged"],
    ["Adaptive selection", "LAJTS (constrained enumeration)",
     "Chooses (k,n,t,m) <b>and the n endpoints</b>; one cached decision per file-size class",
     "Changed - also picks endpoints"],
    ["Data availability", "Systematic Reed-Solomon",
     "n shards; any k rebuild the ciphertext. The only redundancy layer for files", "Unchanged"],
    ["Off-chain addressing", "IPFS CIDs, computed locally",
     "Names every shard and batch by its fingerprint", "Unchanged"],
    ["Key protection", "TDH2 labelled threshold encryption; private key Shamir-shared at setup",
     "Locks K so t of m authorities are needed, and ties the locked key to one file, policy and "
     "owner", "Changed - was plain threshold ElGamal"],
    ["Authorisation", "BBS zero-knowledge proof bound to a one-time reader key",
     "Proves the reader holds an allowed credential; replies can only be opened by that reader",
     "Changed - now bound to a one-time key"],
    ["Partial-decryption validity", "DLEQ (Chaum-Pedersen) proof",
     "Lets the reader reject fake replies from an authority", "New"],
    ["File record", "Self-contained, owner-signed with ECDSA",
     "Holds shard CIDs, endpoints, (k,n), (t,m), E(K), nonce, policy ID; also sent to authorities",
     "Changed - replaces manifest and key object"],
    ["Blockchain anchor", "BatchCID + Merkle root + previous hash + time + validator",
     "Commits the chain to the off-chain batch and allows per-record proofs",
     "Changed - adds the Merkle root"],
], [17, 26, 37, 20], status_col=3)
note("<b>Not part of the core contribution</b> (unchanged): custom PoS, Chameleon Hash, "
     "Groth16/Poseidon and per-file Shamir setup. Existing consensus remains as infrastructure; "
     "authority key shares are prepared once before any upload.")
note("<b>Trust rule</b> (new): the key K and the plain file exist only on the user's device. The "
     "node, the storage providers and each single authority never see them.",
     fill=KINDS["new"][0], border=KINDS["new"][1])
h2("Latency rule")
p("Network-heavy operations run in parallel. Retrieval waits for the first k valid shards out of "
  "the k + 1 asked and the first t valid authority replies out of m, not for all of them. "
  "Nothing is fetched in sequence before the two branches start except the record itself, and "
  "on a full node not even that.")

# ── Upload ──────────────────────────────────────────────────
story.append(PageBreak())
h1("Upload pipeline", "From user file to a signed receipt; batching and anchoring follow in "
                      "the background.")
story.append(Legend(WIDTH))
upload = FlowChart([
    [Node("1. Start", "The client has the file F, the owner's key pair and the access policy "
                      "ID. It picks a random fileID. Everything up to step 6 runs on the "
                      "user's device.")],
    [Node("2. Encrypt", "Random 256-bit key K and 96-bit nonce N. "
                        "C = AES-256-GCM(K, N, F), including the 128-bit tag.")],
    [Node("3. Read the LAJTS decision", "Look up the cached choice for this file's size class: "
                                        "k, n, t, m <b>and the n endpoints</b>. Nothing is "
                                        "probed during the upload.", "changed")],
    [Node("4A. Reed-Solomon + CIDs", "C becomes n shards; the first k are C itself cut into k "
                                     "parts. Each shard's CID is computed locally."),
     Node("4B. Lock K with TDH2", "Label L = SHA-256(fileID, policyID, owner key). E(K) is "
                                  "encrypted under the (t,m) profile key and carries a validity "
                                  "proof. No authority is contacted.", "changed")],
    [Node("5. Upload shards", "All n shards at once over connections that are already open, one "
                              "per failure domain. Wait for all n confirmations. No manifest "
                              "object.", "changed")],
    [Node("6. Build and sign the record", "R = { fileID, owner key, (k,n), endpoints, "
                                          "cid[1..n], (t,m), E(K), N, policyID, timestamp }, "
                                          "signed with ECDSA. Replaces the manifest and the "
                                          "key object.", "changed")],
    [Node("7. Admit and receipt", "The node checks the signature, the timestamp and the E(K) "
                                  "validity proof, writes R to its durable mempool, and returns "
                                  "a signed receipt with the hash of R and the admission time.",
          "new", highlight=True, extra="USER'S WAIT ENDS HERE")],
    [Node("8. Dual-trigger batch", "Close the batch when B records are waiting OR the oldest "
                                   "has waited Delta.", dashed=True)],
    [Node("9. Merkle root + anchor", "Merkle root over the record hashes; store the batch "
                                     "off-chain with full replication; commit blockHash = "
                                     "SHA-256(prevHash, BatchCID, MerkleRoot, timestamp, "
                                     "validator). Index each record with its Merkle proof.",
          "changed", dashed=True)],
], WIDTH, dividers={6: "Background - not on the user's critical path"},
    branch_labels={2: "in parallel on the device"})
story.append(upload)
story.append(Spacer(1, 6))
p("<font size='9'>An upload costs one round of parallel shard uploads plus one request to the "
  "node. Between steps 7 and 9 a record is protected by the owner's signature and the node's "
  "receipt, not yet by the chain; that gap is at most Delta.</font>")

# ── Retrieval ───────────────────────────────────────────────
story.append(PageBreak())
h1("Retrieval pipeline", "The left branch collects the encrypted file and the right branch "
                         "collects the key. They meet only on the reader's device.")
story.append(Legend(WIDTH))
retrieval = FlowChart([
    [Node("1. Get and verify the record", "Full node: read R and its Merkle proof from the "
                                          "local index (no network request). Light client: "
                                          "one request to a node. Check the proof against the "
                                          "anchored Merkle root and the owner's signature. "
                                          "Not yet anchored: check the node's receipt.",
          "changed")],
    [Node("2A. Storage branch", "Request the k data shards plus one spare from the fastest "
                                "endpoints. A shard later than the hedge timeout triggers one "
                                "more endpoint.", "changed"),
     Node("2B. Authority branch", "Make a one-time key pair and nonce = (timestamp, hash of R, "
                                  "one-time public key, random value). Derive a BBS proof bound "
                                  "to the nonce. Send (R, policy, proof, nonce) to all m "
                                  "authorities at once.", "changed")],
    [Node("3A. Collect shards", "Check each arriving shard against its CID; a mismatch counts "
                                "as missing. Stop at the first k valid shards and cancel the "
                                "rest."),
     Node("3B. Each authority", "Runs the five checks (next page). If all pass: partial "
                                "decryption + DLEQ proof, both encrypted to the reader's "
                                "one-time key.", "new")],
    [Node("Join or decode", "If the k data shards arrived, join them. Otherwise run a "
                            "Reed-Solomon decode.", "changed"),
     Node("4. Rebuild K", "Open the replies, keep those whose DLEQ proof verifies, combine the "
                          "first t into K (Lagrange). Cancel the rest.", "changed")],
    [Node("5. Decrypt", "F = AES-256-GCM.Dec(K, N, C). If the tag check fails, the file is "
                        "rejected.")],
    [Node("6. Return the file", "The plain file exists only on the reader's device.")],
], WIDTH, branch_labels={0: "both branches start at the same time"})
story.append(retrieval)
story.append(Spacer(1, 7))
story.append(boxed([
    Paragraph("<b>Why retrieval stays fast.</b> Both branches need one network round each and "
              "run at the same time, so the reader waits for the slower one, not the sum. Only "
              "T_record comes before them.", CELL),
    Spacer(1, 4),
    Paragraph(mono("L_read  ~  T_record + max(T_shards, T_auth) + T_decode + T_AES"), CELL)]))

# ── Authority checks ────────────────────────────────────────
story.append(PageBreak())
h1("What each authority checks", "All five are local computation: no authority fetches "
                                 "anything, so the branch stays one round.")
table(["#", "Check", "What it stops"], [
    ["1", "The owner's ECDSA signature on R is valid", "Forged or altered records"],
    ["2", "The label recomputed from R (fileID, policyID, owner key) matches E(K), and the "
          "validity proof verifies", "Copying an encrypted key into another record (Problem 1)"],
    ["3", "The policy sent with the request hashes to the policyID in R",
     "Swapping in an easier policy (Problem 5)"],
    ["4", "The timestamp in the nonce is inside the freshness window, and the nonce names this "
          "record", "Old requests replayed later, or against another file (Problem 5)"],
    ["5", "The BBS proof satisfies the policy and is bound to the nonce",
     "Readers without a credential, and proofs moved to another one-time key (Problem 2)"],
], [5, 52, 43])
p("If all five pass, the authority computes its partial decryption with a DLEQ proof and "
  "encrypts both to the reader's one-time key. If any fails, it refuses and names the check.")

h2("Who does what, and who can see what")
table(["Party", "What it does", "Can see", "Must never see"], [
    ["Client (owner's or reader's device)", "Encrypts, splits, locks K, signs the record. On "
     "reading: builds the proof, combines partial decryptions, decrypts",
     "Everything about its own file", "-"],
    ["Node", "Checks records, keeps the durable mempool, builds batches, anchors them, serves "
     "records with Merkle proofs", "Public records and ciphertext", "K and the plain file"],
    ["Storage providers", "Hold one encrypted shard each", "One ciphertext shard",
     "K and the plain file"],
    ["Authorities (m)", "Hold one key share each; check requests; return an encrypted partial "
     "decryption", "The record, the proof, their own share", "K (fewer than t cannot rebuild it)"],
    ["Credential issuer", "Signs credentials", "Who it issued credentials to",
     "Which files a holder later reads"],
    ["Blockchain", "Stores one small anchor per batch", "Hashes only", "Any file content"],
], [19, 35, 23, 23])
h2("Two ways a client can connect")
table(["Mode", "How the record is obtained", "Cost before the branches"], [
    ["Full node", "Read from the local index kept next to the node", "No network request"],
    ["Light client", "Ask a node for R and its Merkle proof; check the proof against block "
                     "headers the client holds. The node does not have to be trusted",
     "One network round"],
], [16, 60, 24])

# ── LAJTS ───────────────────────────────────────────────────
story.append(PageBreak())
h1("LAJTS: Latency-Aware Joint Threshold Selector",
   "Simple constrained search; the novelty is the joint formulation and the latency-aware "
   "decision rule.")
h2("Inputs")
table(["Input", "Meaning", "Source", "Status"], [
    ["Storage endpoints", "Places a shard can go, grouped by <b>failure domain</b> (two accounts "
                          "at one provider are one domain)", "Deployment setup",
     "Changed - at least 8, with failure domains"],
    ["Authority profiles", "Ready-made (t,m) groups, each with its own public key: (2,3), (3,5), "
                           "(4,7)", "Created once at setup", "Unchanged"],
    ["p_s, p_a", "How often a storage endpoint or an authority is up", "Telemetry", "Unchanged"],
    ["RTT and bandwidth per endpoint", "How fast each endpoint answers and transfers",
     "Telemetry", "Changed - now explicit"],
    ["q", "Assumed chance one authority is compromised", "Threat-model setting", "Unchanged"],
    ["A_min, R_max, O_max", "Minimum availability, maximum compromise risk, maximum overhead",
     "Policy", "Unchanged"],
], [19, 41, 17, 23], status_col=3)
h2("Core calculations (simple independent-node model) - unchanged")
story.append(boxed([Paragraph(mono(line), CELL) for line in [
    "Storage availability:    A_s(k,n) = sum_{i=k..n} C(n,i) p_s^i (1-p_s)^(n-i)",
    "Authority availability:  A_a(t,m) = sum_{i=t..m} C(m,i) p_a^i (1-p_a)^(m-i)",
    "Compromise risk:         R_c(t,m) = sum_{i=t..m} C(m,i) q^i (1-q)^(m-i)",
    "End-to-end availability: A_joint  = A_s x A_a",
]], fill=LIGHT, border=GREY))
story.append(Spacer(1, 6))
h2("Latency predictor - new")
story.append(boxed([Paragraph(mono(line), CELL) for line in [
    "Shard time per endpoint:  T_e = RTT_e + (|C| / k) / BW_e",
    "Predicted read:           L = max( k-th fastest of the k+1 asked,",
    "                                   t-th fastest of the m authorities ) + T_AES",
]], fill=KINDS["new"][0], border=KINDS["new"][1]))
story.append(Spacer(1, 4))
p("A larger k means smaller shards, so each transfer is faster. Using the k-th fastest instead "
  "of the average is what makes the predictor match a pipeline that stops at the first k replies.")
h2("Selection logic")
steps([
    "List every (k,n) the endpoint pool allows, <b>at most one shard per failure domain</b>, and "
    "pair each with every pre-generated (t,m) profile.",
    "Reject any configuration where A_joint &lt; A_min, R_c &gt; R_max, or n/k &gt; O_max.",
    "For each survivor, <b>pick the n fastest eligible endpoints</b> and predict the read latency "
    "with the k-th / t-th fastest rule.",
    "Select the feasible configuration with the lowest predicted latency. Use storage overhead "
    "as the tie-breaker.",
    "<b>Store one decision per file-size class</b> and recompute when telemetry refreshes. "
    "Uploads just read the stored answer.",
])
story.append(PageBreak())
h1("Optimisation statement and why choosing jointly matters",
   "The objective is unchanged. The worked example from the Revision 3 document shows why the "
   "two thresholds must be chosen together; its numbers are illustrative, computed from assumed "
   "telemetry, not measured.")
story.append(boxed([Paragraph(
    "<b>Optimisation statement</b> (unchanged)<br/>Choose (k,n,t,m) to minimise predicted "
    "retrieval latency<br/>subject to:&nbsp; A_joint &gt;= A_min,&nbsp; R_c &lt;= R_max,&nbsp; "
    "n/k &lt;= O_max", ParagraphStyle("opt", parent=CELL, alignment=TA_CENTER, fontSize=9.5,
                                      leading=14))], fill=LIGHT, border=BLUE))

story.append(Spacer(1, 6))
h2("Worked example")
p("Setting: a 6 MB file, 8 storage endpoints with bandwidth between 1.0 and 2.0 MB/s, "
  "p_s = 0.95, p_a = 0.98, q = 0.05. Limits: A_min = 0.994, R_max = 0.01, O_max = 2.0. "
  "Authority profiles (2,3), (3,5) and (4,7) have predicted waits of 0.105 s, 0.130 s and 0.160 s.")
table(["Strategy", "(k,n)", "(t,m)", "A_joint", "R_c", "Overhead", "Predicted read", "Verdict"], [
    ["Fixed, small", "(2,3)", "(2,3)", "0.9916", "0.0073", "1.50", "1.58 s", "Fails availability"],
    ["Fixed, cautious", "(4,8)", "(4,7)", "0.99998", "0.0002", "2.00", "0.95 s",
     "Passes, slow and costly"],
    ["Independent (each side reaches sqrt(A_min))", "(5,8)", "(2,3)", "0.9984", "0.0073", "1.60",
     "0.90 s", "Passes"],
    ["Authority first, then storage", "(5,7)", "(2,3)", "0.9951", "0.0073", "1.40", "0.90 s",
     "Passes"],
    ["<b>LAJTS, joint</b>", "<b>(6,8)</b>", "<b>(3,5)</b>", "<b>0.9941</b>", "<b>0.0012</b>",
     "<b>1.33</b>", "<b>0.805 s</b>", "<b>Passes, fastest and cheapest</b>"],
], [24, 8, 8, 10, 9, 12, 12, 17])
bullets([
    "Storage (6,8) is the fastest option because its shards are smallest, but its availability "
    "alone is only 0.9942.",
    "Paired with the fastest authority profile (2,3), the product is 0.9930, which fails the "
    "limit. Any method that fixes the authority side first must reject (6,8).",
    "Paired with (3,5), whose availability is 0.99992, the product is 0.9941 and passes.",
    "Profile (3,5) is 25 ms slower than (2,3), but the authority branch is not the bottleneck: "
    "the storage branch takes 0.805 s, so the extra 25 ms is hidden inside the max(...).",
])
note("In this example the joint choice is about 11% faster than independent selection, stores "
     "about 17% less, and has a six times lower compromise risk. That trade is invisible to any "
     "method that chooses the two thresholds separately. The prototype's unit tests reproduce "
     "these configurations.")

story.append(CondPageBreak(115 * mm))
h2("Low-latency implementation rules")
table(["Rule", "Status"], [
    ["Use cached telemetry instead of probing the network on every upload", "Unchanged"],
    ["Pre-create threshold authority profiles", "Unchanged"],
    ["Upload shards concurrently, one per failure domain", "Changed - failure domains"],
    ["Compute CIDs locally", "Unchanged"],
    ["Stop at the first k shards and the first t authority replies", "Unchanged"],
    ["Ask only the k + 1 fastest endpoints and hedge a late shard", "New"],
    ["Keep connections open and reuse them", "New"],
    ["Put the record, the manifest and E(K) in one object", "New"],
    ["Check the access proof inside each authority request", "New"],
    ["End the user's upload wait at the signed receipt", "New"],
    ["Use batch size OR timeout to avoid mempool waiting", "Unchanged"],
], [72, 28], status_col=1)
p("<font size='9'><b>Reason</b> (unchanged): the prototype is network-bound, so the design avoids "
  "adding sequential network stages.</font>")

doc = SimpleDocTemplate(OUT, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                        topMargin=16 * mm, bottomMargin=20 * mm,
                        title="From the Original Pipeline to Revision 3",
                        author="Thesis prototype")
doc.build(story, onFirstPage=footer, onLaterPages=footer)
print(f"Wrote {OUT}")
