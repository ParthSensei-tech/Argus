"""
Argus — Introduction & Walkthrough Guide
A 6-page judge-facing document: what Argus is, the vocabulary it uses, and a
click-by-click path through every screen, ending with what is real and what is seeded.
  Page 1: Cover, what Argus is, access + demo logins, the five-minute path, roles
  Page 2: The concepts in plain words, and where each one appears on screen
  Page 3: Walkthrough 1 - sign in, dashboard, approve knowledge, submit content
  Page 4: Walkthrough 2 - the review cockpit: findings, proof, agents, repair, decide
  Page 5: Walkthrough 3 - calibration, abstentions, graph, change impact, audit, team
  Page 6: Edge cases to try, what is real vs seeded, configuration facts
"""

import pymupdf


def rgb(hex_code: str):
    """Convert hex string (e.g. '#1E40AF' or '1E40AF') to PyMuPDF (r, g, b) tuple in 0..1."""
    hex_code = hex_code.lstrip("#")
    return tuple(int(hex_code[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


# Brand Color Palette (shared with generate_submission_pdf.py)
C_PRIMARY = rgb("#1E1B4B")
C_SECONDARY = rgb("#4338CA")
C_GOLD = rgb("#D97706")
C_DARK = rgb("#090412")
C_TEXT = rgb("#334155")
C_MUTED = rgb("#64748B")
C_BG_LIGHT = rgb("#F8FAFC")
C_CARD = rgb("#F1F5F9")
C_BORDER = rgb("#CBD5E1")
C_WHITE = rgb("#FFFFFF")
C_SUCCESS = rgb("#16A34A")
C_INFO_BG = rgb("#EFF6FF")
C_TINT = rgb("#E0E7FF")

PAGE_WIDTH = 595.32
PAGE_HEIGHT = 841.92
TOTAL_PAGES = 6


def draw_header_footer(page, page_num, total_pages=TOTAL_PAGES):
    page.insert_text(
        pymupdf.Point(40, 42),
        "ARGUS - INTRODUCTION & WALKTHROUGH",
        fontname="helv",
        fontsize=8.5,
        color=C_PRIMARY,
    )
    right_label = "How to read the product, screen by screen"
    page.insert_text(
        pymupdf.Point(PAGE_WIDTH - 40 - pymupdf.get_text_length(right_label, fontname="helv", fontsize=8.5), 42),
        right_label,
        fontname="helv",
        fontsize=8.5,
        color=C_MUTED,
    )
    page.draw_line(pymupdf.Point(40, 48), pymupdf.Point(PAGE_WIDTH - 40, 48), color=C_BORDER, width=0.75)

    page.draw_line(
        pymupdf.Point(40, PAGE_HEIGHT - 40),
        pymupdf.Point(PAGE_WIDTH - 40, PAGE_HEIGHT - 40),
        color=C_BORDER,
        width=0.75,
    )
    page.insert_text(
        pymupdf.Point(40, PAGE_HEIGHT - 26),
        "Project Argus - https://argus-drab-omega.vercel.app",
        fontname="helv",
        fontsize=8,
        color=C_MUTED,
    )
    page.insert_text(
        pymupdf.Point(PAGE_WIDTH - 90, PAGE_HEIGHT - 26),
        f"Page {page_num} of {total_pages}",
        fontname="helv",
        fontsize=8,
        color=C_MUTED,
    )


def draw_card(page, rect, bg_color=C_CARD, border_color=C_BORDER):
    page.draw_rect(rect, fill=bg_color, color=border_color, width=0.75)


def insert_multiline_text(page, text_lines, start_x, start_y, fontname="helv",
                          fontsize=9.5, line_spacing=13, color=C_TEXT):
    curr_y = start_y
    for line in text_lines:
        page.insert_text(pymupdf.Point(start_x, curr_y), line,
                         fontname=fontname, fontsize=fontsize, color=color)
        curr_y += line_spacing
    return curr_y


def wrap(text, width_pt, fontname="helv", fontsize=9.0):
    """Greedy word wrap measured with real font metrics, so a column never spills into the next."""
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if not cur or pymupdf.get_text_length(trial, fontname=fontname, fontsize=fontsize) <= width_pt:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


def section(page, y, title, rule_width=1.5, rule_color=None):
    page.insert_text(pymupdf.Point(40, y), title, fontname="helv", fontsize=12, color=C_PRIMARY)
    page.draw_line(pymupdf.Point(40, y + 4), pymupdf.Point(PAGE_WIDTH - 40, y + 4),
                   color=rule_color or C_SECONDARY, width=rule_width)
    return y + 17


# ─────────────────────────────────────────────────────────────────────────────
# PAGE 1: What Argus is, access, the five-minute path
# ─────────────────────────────────────────────────────────────────────────────
def build_page_1(doc):
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    draw_header_footer(page, 1)

    # Hero
    page.draw_rect(pymupdf.Rect(40, 60, PAGE_WIDTH - 40, 148), fill=C_PRIMARY, color=None)
    page.insert_text(pymupdf.Point(60, 94), "PROJECT ARGUS", fontname="helv", fontsize=23, color=C_WHITE)
    page.insert_text(pymupdf.Point(60, 115), "Introduction & Walkthrough Guide",
                     fontname="helv", fontsize=13, color=C_TINT)
    page.insert_text(pymupdf.Point(60, 136), "What it verifies, why it says so, and how to drive every screen in five minutes",
                     fontname="helv", fontsize=8.6, color=rgb("#C7D2FE"))

    # 1. What Argus is
    y = section(page, 172, "1. WHAT ARGUS IS")
    intro = [
        "Marketing teams now publish far more copy than any brand office can read, and generative models have made",
        "the gap wider: unapproved competitor comparisons, stale customer numbers, banned guarantee language and off-brand",
        "visuals reach production because no human saw the draft in time.",
        "",
        "Argus sits between the draft and the publish button. Seven specialist agents check each piece of content against",
        "your approved facts, policies, terms and visual rules, and every problem they flag carries the exact document",
        "passage, the rule version and the approval date behind it. Nothing gets a bare score.",
        "",
        "The agents never publish anything. A named human approves, requests changes or rejects, and that decision joins a",
        "hash-chained audit ledger. Where the software is not confident enough to be trusted, it says so and routes the",
        "item to a person instead of guessing."
    ]
    y = insert_multiline_text(page, intro, 40, y, fontsize=8.8, line_spacing=12.4) + 14

    # 2. Access
    y = section(page, y, "2. OPEN IT")
    box = pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + 104)
    draw_card(page, box, bg_color=C_INFO_BG, border_color=C_SECONDARY)
    access = [
        "FRONTEND (start here)   https://argus-drab-omega.vercel.app",
        "BACKEND API                    https://argus-t083.onrender.com      (health: /health, docs: /docs)",
        "",
        "Sign in with a demo account - one click from the login screen, no registration needed:",
        "   admin@argus.demo        Administrator - rules, team, verification, everything",
        "   reviewer@argus.demo   Reviewer - decides on content, cannot edit approved rules",
        "   editor@argus.demo     Editor - submits content, sees its own reviews",
        "   password for all three:   Demo1234!",
    ]
    insert_multiline_text(page, access, 52, y + 15, fontsize=8.2, line_spacing=11.8, color=C_DARK)
    y += 116

    # 3. Five-minute path
    y = section(page, y, "3. THE FIVE-MINUTE PATH")
    steps = [
        ("1", "Sign in as admin@argus.demo.", "You land on the Dashboard: this workspace's counts, the seven agent stages and their last run, and the trust panels."),
        ("2", "Open Knowledge and read a rule.", "Approved facts, policies, terms and visual assets are the evidence every review is measured against."),
        ("3", "Open New review and press a demo preset.", "Try 'Competitor + guarantee' - it loads copy that breaks two approved rules and nothing else needs typing."),
        ("4", "Submit, then read the review.", "Findings arrive with cited evidence, a proof trace, per-agent run times, and an optional constraint-solved repair."),
        ("5", "Decide as a human.", "Approve, request changes or reject, with a reason. A critical finding makes the justification mandatory."),
        ("6", "Follow the consequences.", "Change Impact shows what a rule edit invalidates; Audit proves the ledger was not rewritten."),
    ]
    for num, head, detail in steps:
        page.draw_circle(pymupdf.Point(48, y - 3), 7.5, fill=C_SECONDARY, color=None)
        page.insert_text(pymupdf.Point(45.6 if num == "1" else 45.2, y), num,
                         fontname="helv", fontsize=8.5, color=C_WHITE)
        page.insert_text(pymupdf.Point(62, y), head, fontname="helv", fontsize=8.8, color=C_PRIMARY)
        page.insert_text(pymupdf.Point(62, y + 11), detail, fontname="helv", fontsize=7.8, color=C_TEXT)
        y += 27

    # Footer note
    note = pymupdf.Rect(40, y + 4, PAGE_WIDTH - 40, y + 42)
    draw_card(page, note, bg_color=rgb("#FEF3C7"), border_color=C_GOLD)
    insert_multiline_text(
        page,
        ["Nothing in this guide asks you to trust a claim you cannot check. Page 6 lists exactly which data in the",
         "demo is seeded, which model calls are live, and which features are switched off on the free host and why."],
        52, y + 18, fontsize=8.0, line_spacing=11.5, color=C_DARK)

    # At a glance
    y += 56
    glance = [
        ("7", "specialist agents", "Intake, knowledge, claims, policy, visual, adjudication, correction - timed and labelled individually."),
        ("9", "in-app screens", "Dashboard, knowledge, reviews, review cockpit, graph, change impact, audit and team - all live API, no mock data layer."),
        ("238", "backend tests", "The pytest suite that runs before every push, covering the agents, the solver, calibration, RBAC and the hash chain."),
        ("0", "auto-publications", "No content reaches 'approved' without a named human decision recorded in the audit ledger."),
    ]
    cw = (PAGE_WIDTH - 80 - 18) / 4
    for i, (big, unit, detail) in enumerate(glance):
        x0 = 40 + i * (cw + 6)
        draw_card(page, pymupdf.Rect(x0, y, x0 + cw, y + 86), bg_color=C_BG_LIGHT, border_color=C_BORDER)
        page.draw_rect(pymupdf.Rect(x0, y, x0 + cw, y + 3), fill=C_SECONDARY, color=None)
        page.insert_text(pymupdf.Point(x0 + 8, y + 30), big, fontname="hebo", fontsize=17, color=C_PRIMARY)
        page.insert_text(pymupdf.Point(x0 + 8, y + 42), unit, fontname="helv", fontsize=8.0, color=C_GOLD)
        insert_multiline_text(page, wrap(detail, cw - 16, fontsize=6.9), x0 + 8, y + 55,
                              fontsize=6.9, line_spacing=9, color=C_TEXT)


# ─────────────────────────────────────────────────────────────────────────────
# PAGE 2: Vocabulary
# ─────────────────────────────────────────────────────────────────────────────
def build_page_2(doc):
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    draw_header_footer(page, 2)

    y = section(page, 66, "4. THE VOCABULARY, IN PLAIN WORDS")
    page.insert_text(pymupdf.Point(40, y + 6),
                     "Every term below is a label you will see on screen. This page is the glossary for the rest of the guide.",
                     fontname="helv", fontsize=8.4, color=C_MUTED)
    y += 22

    headers = ["Term on screen", "What it actually means", "Where you see it"]
    col_x = [40, 168, 396]
    col_w = [122, 222, PAGE_WIDTH - 40 - 396 - 6]

    th = pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + 19)
    page.draw_rect(th, fill=C_PRIMARY, color=None)
    for i, h in enumerate(headers):
        page.insert_text(pymupdf.Point(col_x[i] + 6, y + 13), h, fontname="helv", fontsize=8.3, color=C_WHITE)
    y += 19

    rows = [
        ("Approved knowledge",
         "A fact, policy, term or visual asset a human has approved. Only approved items are evidence; pending drafts "
         "are quarantined and can never block content.", "Knowledge"),
        ("Finding",
         "One concrete problem in one span of content, with a severity (critical, major, minor) and a category such as "
         "contradicted fact or banned term.", "Review detail"),
        ("Evidence / citation",
         "The approved rule behind a finding: its text, its version number, who approved it and the effective date.",
         "Review detail, under each finding"),
        ("Why Argus reached this outcome",
         "The proof trace. The assumptions, the rules applied, the rebuttals considered and why they lost - a defeasible "
         "argument you can expand rather than an assertion you must trust.", "Review detail, per finding"),
        ("Agent run",
         "How long each of the seven stages took, whether a model or the rule engine answered it, and what it spent.",
         "Review detail, lower panel"),
        ("Risk level",
         "Low, medium, high or critical, taken from the worst unresolved finding rather than averaged away.",
         "Reviews list, review detail"),
        ("Engine badge",
         "Whether this run was model-produced, partly model-produced, or the rules standing in after a model failed. "
         "Hover it for the reason.", "Review detail header, reviews list"),
        ("Abstained / needs a human",
         "Selective prediction. Confidence did not clear a calibrated threshold, so Argus withholds the automation and "
         "routes the item to a person instead of guessing.", "Prediction card, Dashboard queue"),
        ("Calibration / coverage",
         "How often the automation was right on examples a reviewer already labelled, and what share of items it may "
         "decide. Fitted per category, only on enough evidence.", "Dashboard trust panels"),
        ("Repair",
         "A minimal rewrite that satisfies every hard rule, computed by the CP-SAT constraint solver and then verified "
         "for meaning. Shown as Original / Changes / Repaired, and it is a suggestion, never an edit.",
         "Review detail, repair card"),
        ("Change impact",
         "Re-version an approved rule and the knowledge graph finds the older content that depended on it, then opens an "
         "event so a reviewer reassesses instead of leaving a stale claim standing.", "Change Impact"),
        ("Audit chain",
         "Append-only ledger of decisions and revisions. Each entry hashes the one before it, so a recomputation shows "
         "whether any row was edited or removed afterwards.", "Audit"),
        ("Pending / Approved / Rejected",
         "The three states a knowledge rule moves through. Pending is evidence to nobody - only an approved rule can "
         "raise a finding, which is what makes the approval step mean something.", "Knowledge, per row"),
        ("Coverage note",
         "When individual stages lost their model answer, the review names exactly which ones did rather than leaving "
         "you to work out which findings came from rules.", "Review detail header"),
        ("Override justification",
         "The reason you must type to approve content that still carries an unresolved critical finding. It is stored "
         "with your identity, not discarded.", "Decide panel"),
    ]

    for idx, (term, meaning, where) in enumerate(rows):
        term_lines = wrap(term, col_w[0], fontsize=7.6)
        meaning_lines = wrap(meaning, col_w[1], fontsize=7.3)
        where_lines = wrap(where, col_w[2], fontsize=7.2)
        row_h = 10 + 10 * max(len(term_lines), len(meaning_lines), len(where_lines))
        page.draw_rect(pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + row_h),
                       fill=C_BG_LIGHT if idx % 2 == 0 else C_WHITE, color=C_BORDER, width=0.4)
        insert_multiline_text(page, term_lines, col_x[0] + 6, y + 14, fontsize=7.6, line_spacing=10, color=C_PRIMARY)
        insert_multiline_text(page, meaning_lines, col_x[1] + 6, y + 14, fontsize=7.3, line_spacing=10, color=C_TEXT)
        insert_multiline_text(page, where_lines, col_x[2] + 6, y + 14, fontsize=7.2, line_spacing=10, color=C_GOLD)
        y += row_h

    y += 14
    card = pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + 56)
    draw_card(page, card, bg_color=C_INFO_BG, border_color=C_SECONDARY)
    page.draw_rect(pymupdf.Rect(40, y, 44, y + 56), fill=C_SECONDARY, color=None)
    insert_multiline_text(
        page,
        ["One rule holds across all of it: the agents propose, the human disposes.",
         "A model output never changes approved knowledge and never publishes content. Every automation decision -",
         "including the decision to abstain - is written to the audit ledger with the identity that made it."],
        54, y + 16, fontsize=8.2, line_spacing=12, color=C_DARK)


# ─────────────────────────────────────────────────────────────────────────────
# PAGE 3: Walkthrough part 1
# ─────────────────────────────────────────────────────────────────────────────
def build_page_3(doc):
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    draw_header_footer(page, 3)

    y = section(page, 66, "5. WALKTHROUGH - FROM LOGIN TO A REVIEW IN FLIGHT")

    def step(yy, num, title, lines, accent=C_SECONDARY):
        page.draw_rect(pymupdf.Rect(40, yy - 10, PAGE_WIDTH - 40, yy + 8), fill=C_PRIMARY, color=None)
        page.insert_text(pymupdf.Point(48, yy + 2), f"{num}   {title}", fontname="helv", fontsize=9.2, color=C_WHITE)
        yy += 20
        for label, body in lines:
            if label:
                page.insert_text(pymupdf.Point(48, yy), label, fontname="helv", fontsize=8.2, color=accent)
                yy += 11
            page.insert_text(pymupdf.Point(58, yy), body, fontname="helv", fontsize=7.9, color=C_TEXT)
            yy += 11.5
        return yy + 12

    y = step(y, "5.1", "Sign in", [
        ("", "Open https://argus-drab-omega.vercel.app. The login screen lists the three demo accounts as buttons -"),
        ("", "click one. The password is filled for you. The first request may take a few seconds while the free backend wakes up;"),
        ("", "the button shows a spinner and the screen says what it is waiting for rather than sitting blank."),
    ])

    y = step(y, "5.2", "Dashboard - read the state of the workspace", [
        ("You see", "'This workspace' (content reviewed, findings, approval rate, open items), 'Bring your own content', and 'Recent reviews'."),
        ("", "Below them: 'Agent health' - each of the seven stages with its newest run, whether a model or the rules answered,"),
        ("", "which model, and when. It is labelled as the newest recorded run, not a live probe."),
        ("Look for", "'Recurring violations' - the rules content breaks most often, which is where a brand office would actually invest."),
        ("", "The calibration and abstention panels on this page are explained in section 6.4; skip them on the first pass."),
    ])

    y = step(y, "5.3", "Knowledge - the evidence base", [
        ("Left nav", "'Knowledge'. The seeded workspace already holds approved facts, policies, an approved product term and a banned"),
        ("", "guarantee term, plus the brand palette and voice rules."),
        ("", "Each row shows its type, current version (v1, v2, ...) and status. The status badge is the gate: APPROVED items count,"),
        ("", "PENDING items do not. Hover any label for the API name behind it."),
        ("Try it", "Add a rule with 'New rule', leave it pending, then run a review that would break it. Nothing fires - unapproved"),
        ("", "knowledge cannot govern content. Approve it, re-run, and the finding appears. That contrast is the whole point."),
        ("Note", "Approving or re-versioning is deliberately one-shot: the button locks while the request is in flight, because an"),
        ("", "approve writes a derivative item and re-versions the graph. A double click must not create two."),
    ])

    y = step(y, "5.4", "New review - submit content", [
        ("Left nav", "'New review'. Three preset buttons load real demo copy in one click: 'Competitor + guarantee' (critical),"),
        ("", "'Contradicted metrics' (high) and 'Compliant copy' (low). Pick the first one; it needs no typing."),
        ("", "Below the presets: a Title, the content box, and tabs for image, document, email export, video and audio."),
        ("", "The context fields (channel, content type, audience, campaign) are optional - fill them if you want the finding"),
        ("", "scoped to a channel, otherwise leave them and submit."),
        ("On submit", "The review is created in a QUEUED state with its own id and the browser moves to the review screen,"),
        ("", "which keeps itself up to date. You can refresh, go back, or leave and return - the run continues server-side."),
        ("Empty test", "Clear the title and submit. Argus tells you what is missing in its own styled message, on the page."),
    ])

    y = step(y, "5.5", "While it runs", [
        ("", "The review moves QUEUED to a running state and the cockpit shows what is in flight. The work happens on the"),
        ("", "server, so this screen is a view rather than the owner of the run: refresh it, navigate away, open the same"),
        ("", "review in a second tab, and the state you come back to is the true one, not a lost local copy."),
        ("", "Seven stages normally finish in a few seconds on rules alone, or up to about a minute when a live model answers."),
        ("", "Each review carries a bounded model budget - 5 provider calls, 75 seconds of wall clock - so a slow provider"),
        ("", "delays a review and cannot hang one forever. If the budget runs out the rules answer the rest, and the badge says so."),
    ])

    tail = pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + 50)
    draw_card(page, tail, bg_color=rgb("#FEF3C7"), border_color=C_GOLD)
    insert_multiline_text(
        page,
        ["What runs where",
         "Text, image, document and .eml intake work on the hosted demo. Video and audio do not - the free backend has no",
         "ffmpeg or speech weights - so those tabs are visibly disabled with the reason and the screen points you at the .eml",
         "path instead of letting you upload a file and receive a silently incomplete review."],
        52, y + 14, fontsize=8.0, line_spacing=11.5, color=C_DARK)


# ─────────────────────────────────────────────────────────────────────────────
# PAGE 4: The review cockpit
# ─────────────────────────────────────────────────────────────────────────────
def build_page_4(doc):
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    draw_header_footer(page, 4)

    y = section(page, 66, "6. WALKTHROUGH - THE REVIEW COCKPIT")
    page.insert_text(pymupdf.Point(40, y + 4),
                     "This is the screen a judge should spend two minutes on. Everything Argus claims is checkable from here.",
                     fontname="helv", fontsize=8.4, color=C_MUTED)
    y += 20

    blocks = [
        ("6.1  The header - what you are looking at",
         ["Title, campaign, channel, the risk badge and the engine badge. The engine badge is the honest one: 'Model-produced',",
          "'Partly model-produced', 'Rules after a model failure' or 'Rules only'. Hover it and it says why. A review is never",
          "marked FAILED because a model call failed - the rules stand in and the substitution is declared on screen.",
          "The status pill tells you whether the run is still in flight, finished, or waiting on a human."]),
        ("6.2  Findings, with their evidence",
         ["Each finding is one problem in one span of copy: category, severity, the offending text and the suggested fix.",
          "Under it, the citation block names the approved rule, its version, and when it was approved - so 'this is wrong'",
          "always comes with 'according to this rule, as of this date'.",
          "Expand 'Why Argus reached this outcome' for the proof trace: the assumptions the agents made, the rules applied,",
          "the rebuttals that could have cancelled the finding and why they lost. The trace is computed from the run, and the",
          "panel says so when a trace could not be loaded rather than showing an empty box that looks like an all-clear.",
          "The severity ordering is not cosmetic: an unresolved critical finding blocks a plain approve downstream."]),
        ("6.3  Agent runs and repair",
         ["The agent panel lists all seven stages with duration, engine and token spend, in the order they executed.",
          "Stages that answered from their own rules say 'No model used' - it does not hide behind a fake model name.",
          "'Repair' is the constraint engine. Press it and Argus decomposes the copy, builds the hard constraints from the",
          "approved rules, drafts candidates, solves them with CP-SAT for the fewest edits that satisfy everything, then",
          "re-verifies the result. You get an Original / Changes / Repaired view you can copy into the editor.",
          "If verification does not clear, the badge says 'needs a human' instead of presenting the rewrite as safe."]),
        ("6.4  The prediction card - when Argus refuses to decide",
         ["Selective prediction, per category. Each automatable category (factual claims, brand policy, tone and terminology)",
          "has a threshold fitted from reviewer-labelled examples with a 10% error budget. A conclusion only automates if the",
          "model's confidence clears that threshold and the category is calibrated on at least 20 labelled examples.",
          "Otherwise the card says the conclusion is withheld and names the reason: which gate failed and at what threshold",
          "version. The card's bullets are the real gate conditions read from the run, not a generic apology.",
          "A human decision never rewrites the prediction underneath it. Your approve or reject sits alongside the withheld",
          "automation, so the record still shows what the model would have done."]),
        ("6.5  Decide",
         ["Press 'Decide' and choose Approve, Request changes or Reject, with a reason. With an unresolved critical finding,",
          "approving requires an explicit override justification - the field is not optional and the note is stored.",
          "The decision writes an audit event and stamps the reviewer's identity. A re-run does not delete the earlier",
          "decision; both stay in the history, which is the evidence that a human actually decided."]),
        ("6.6  Corrections, accepted one at a time",
         ["Above the repair card, Agent 7's suggestions are listed per finding as Original and Suggested, with the explanation",
          "for each. Accept writes it into the record and the audit trail; reject leaves the original copy standing.",
          "Nothing rewrites your text unless you press the button on that specific suggestion."]),
    ]

    for title, lines in blocks:
        page.draw_rect(pymupdf.Rect(40, y - 10, PAGE_WIDTH - 40, y + 8), fill=C_PRIMARY, color=None)
        page.insert_text(pymupdf.Point(48, y + 2), title, fontname="helv", fontsize=9.2, color=C_WHITE)
        y += 20
        y = insert_multiline_text(page, lines, 50, y, fontsize=7.9, line_spacing=11.6, color=C_TEXT)
        y += 13

    note = pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + 48)
    draw_card(page, note, bg_color=C_INFO_BG, border_color=C_SECONDARY)
    insert_multiline_text(
        page,
        ["Stress it while you are here. Refresh mid-run and the screen re-attaches to the same review. Press Decide twice and",
         "the second press is ignored, not doubled. Open a review whose findings or trace failed to load and you get an error",
         "block with a retry, never an empty panel that reads like an all-clear. Section 8 lists the rest worth trying."],
        52, y + 15, fontsize=8.0, line_spacing=11.5, color=C_DARK)


# ─────────────────────────────────────────────────────────────────────────────
# PAGE 5: Governance screens
# ─────────────────────────────────────────────────────────────────────────────
def build_page_5(doc):
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    draw_header_footer(page, 5)

    y = section(page, 66, "7. WALKTHROUGH - GOVERNANCE AROUND THE REVIEW")

    def panel(yy, title, subtitle, lines, accent=C_SECONDARY):
        rect = pymupdf.Rect(40, yy, PAGE_WIDTH - 40, yy + 18 + 11.2 * len(lines) + 14)
        draw_card(page, rect, bg_color=C_BG_LIGHT, border_color=C_BORDER)
        page.draw_rect(pymupdf.Rect(40, yy, 44, yy + rect.height), fill=accent, color=None)
        page.insert_text(pymupdf.Point(52, yy + 15), title, fontname="helv", fontsize=9.4, color=C_PRIMARY)
        subtitle_x = 52 + pymupdf.get_text_length(title, fontname="helv", fontsize=9.4) + 12
        page.insert_text(pymupdf.Point(subtitle_x, yy + 15), subtitle, fontname="helv", fontsize=7.6, color=C_MUTED)
        insert_multiline_text(page, lines, 52, yy + 30, fontsize=7.9, line_spacing=11.2, color=C_TEXT)
        return yy + rect.height + 13

    y = panel(y, "7.1  Dashboard - Trust", "the automation, measured", [
        "The calibration panel is the honest answer to 'how good is this at deciding on its own'.",
        "Per category it shows coverage (share of items it was willing to automate), how many were abstained,",
        "the measured error rate on reviewer-labelled examples, the example count and the threshold version in force.",
        "Three states are deliberately different words: 'Validated' (calibrated and inside the error budget), 'Not",
        "calibrated' (too few labelled examples, so nothing automates) and 'Out of automation scope' (the category is",
        "not eligible in this configuration - Calibrate is disabled and the tooltip says why, rather than a button",
        "that appears to work and silently does nothing. Fitting runs on demand and only ever changes a threshold."
    ], C_SECONDARY)

    y = panel(y, "7.2  Dashboard - Abstentions", "what it would not decide", [
        "The queue lists every review where Argus withheld a conclusion, grouped per review with the reason next to it.",
        "Working one is a normal review: open it, decide, and the resolution is recorded as the labelled example that",
        "future calibration runs measure against. This is the loop that makes the abstention rate mean something.",
        "The evaluation table beneath shows, per example, what the reviewer concluded, what Argus predicted, and",
        "whether they agree. Rows with no human label are excluded from accuracy rather than counted as correct.",
    ], C_GOLD)

    y = panel(y, "7.3  Graph", "why a finding can be traced", [
        "The knowledge graph renders the same nodes and typed edges the backend stores: organisation, guidelines, policies,",
        "approved facts, terms, content versions, reviews and findings, joined by SUPPORTED_BY, CONTRADICTS, DEPENDS_ON,",
        "REVIEWED_UNDER and SUPERSEDES edges. Click a node for its details; drag, zoom and use the controls freely.",
        "This is the structure behind every citation on the review screen - the proof is stored, not reconstructed for the demo.",
    ], C_PRIMARY)

    y = panel(y, "7.4  Change impact", "the feature static checkers do not have", [
        "Re-version an approved fact on the Knowledge screen (for example the customer count) and Argus traverses the",
        "graph to find every piece of content that depended on the old value, then opens a change impact event listing them.",
        "'Reassess' re-runs the pipeline over the affected content; 'Mark resolved' closes the event once a reviewer has read",
        "the results. The seeded workspace ships one of these events already populated, so the screen is never empty.",
        "Without this, a compliance tool quietly blesses last year's correct claim after this year's number changes.",
    ], C_SECONDARY)

    y = panel(y, "7.5  Audit and Team", "who did what, and could it be true", [
        "Audit is the append-only ledger: every login, submission, finding, decision, override, approval and re-version, with",
        "actor, timestamp and payload hash. 'Verify chain' recomputes the SHA-256 links and reports how many entries are",
        "reachable from the first - it is a computation, not a caption. Rows that do not reconcile are counted on screen.",
        "Team lists members and roles. Admin, Reviewer and Editor are enforced server-side per tenant: an Editor cannot",
        "approve knowledge, and a Reviewer's approvals do not count as rule administration.",
    ], C_DARK)

    y = panel(y, "7.6  Reviews", "the queue you would actually work", [
        "One row per review: title, status, risk, engine badge, abstention count and when it last moved. The chips above the",
        "table are All, Needs a human, Awaiting review, Completed and Failed, each carrying its own count, and the chosen",
        "filter lives in the URL - so a view you want to show someone is a link, and a refresh does not lose it.",
        "'Needs a human' is the queue that matters on this screen: reviews holding a conclusion Argus refused to automate.",
        "The list follows a running review without a manual refresh, and a filter that matches nothing says what it filtered",
        "out rather than rendering an empty table.",
    ], C_SECONDARY)

    y = panel(y, "7.7  The same product over HTTP", "for anyone who prefers to check the API", [
        "https://argus-t083.onrender.com/docs serves the live OpenAPI surface, and every screen above is an ordinary call:",
        "POST /api/v1/auth/login, POST /api/v1/reviews for the pipeline, GET /reviews/{id}/findings/{fid}/trace for the proof,",
        "POST /reviews/{id}/repair, /reviews/{id}/decision, POST /calibration/runs, GET /impact-events, /audit/verify, /members",
        "and /meta/capabilities. Requests are tenant-scoped from the bearer token, so a token from one organisation cannot",
        "read another's rows - the same isolation the three demo roles demonstrate from the UI side.",
    ], C_GOLD)


# ─────────────────────────────────────────────────────────────────────────────
# PAGE 6: Edge cases, honesty, facts
# ─────────────────────────────────────────────────────────────────────────────
def build_page_6(doc):
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    draw_header_footer(page, 6)

    y = section(page, 66, "8. THINGS TO TRY, BECAUSE THEY ARE THE ONES THAT BREAK PRODUCTS")
    page.insert_text(pymupdf.Point(40, y + 4),
                     "Every line below was run against the live demo before this document was written.",
                     fontname="helv", fontsize=8.2, color=C_MUTED)
    y += 18

    headers = ["Do this", "What happens"]
    page.draw_rect(pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + 18), fill=C_PRIMARY, color=None)
    page.insert_text(pymupdf.Point(46, y + 12), headers[0], fontname="helv", fontsize=8.3, color=C_WHITE)
    page.insert_text(pymupdf.Point(232, y + 12), headers[1], fontname="helv", fontsize=8.3, color=C_WHITE)
    y += 18

    cases = [
        ("Submit a review with no title", "The form names the missing field in its own styled message, on the page, and keeps what you typed."),
        ("Click Submit three times fast", "One review. The button locks while the request is in flight, and the server enforces the same rule again."),
        ("Refresh while a review is running", "The screen re-attaches to the same review id and the run keeps going. Nothing is lost, nothing restarts."),
        ("Decide twice, or approve over a critical", "The second press is ignored. Approving over an unresolved critical asks for an override reason and stores it."),
        ("Upload a video or audio file", "The tab is disabled on the hosted demo with the reason shown, and the screen offers the .eml path instead."),
        ("Send a 25 MB file, or a .zip", "Rejected at the boundary with a clear size or type message. No worker is started, no spinner hangs."),
        ("Open a review that no longer exists", "A not-found state with a way back, not a blank column or an endless skeleton."),
        ("Log in as editor@argus.demo", "Knowledge approval and the team screen are gated. The API refuses the same calls the UI hides."),
        ("Break the model on purpose", "If the provider rate-limits or returns junk, the stage falls back to its rules, the engine badge says so, and the review still completes."),
    ]
    for idx, (do_, res) in enumerate(cases):
        do_lines = wrap(do_, 176, fontsize=7.6)
        res_lines = wrap(res, 314, fontsize=7.4)
        n = max(len(do_lines), len(res_lines))
        row_h = 8 + 9.6 * n
        page.draw_rect(pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + row_h),
                       fill=C_BG_LIGHT if idx % 2 == 0 else C_WHITE, color=C_BORDER, width=0.4)
        insert_multiline_text(page, do_lines, 46, y + 12.5, fontsize=7.6, line_spacing=9.6, color=C_PRIMARY)
        insert_multiline_text(page, res_lines, 232, y + 12.5, fontsize=7.4, line_spacing=9.6, color=C_TEXT)
        y += row_h

    y += 16
    y = section(page, y, "9. WHAT IS REAL IN THE DEMO, AND WHAT IS SEEDED")
    honest = [
        "SEEDED, NOT REAL COMPANY DATA. The organisation 'Nexus Technologies', its facts, policies and terms, its brand",
        "profile and its sample campaign copy are demonstration fixtures loaded by backend/scripts/seed.py. They stand for",
        "whatever an enterprise's real approved knowledge base would be. Nothing in them describes a real customer.",
        "",
        "MEASURED, NOT GUARANTEED. Calibration coverage and error rates are computed from the labelled examples that exist",
        "in the workspace. On a small seed those numbers demonstrate that the mechanism works - they are not an accuracy",
        "claim about the product, and the UI states 'not calibrated' rather than smoothing over a thin sample.",
        "",
        "SWITCHED OFF, AND SAID SO. Video and audio transcription and in-image OCR need ffmpeg, tesseract and speech",
        "weights that the free host does not carry, so they run only under 'docker compose up --build'. The backend reports",
        "its capabilities and the UI obeys them. Retrieval vectors on the hosted demo use the free hash embedding provider",
        "rather than a paid embedding model; semantic ranking quality is better with one, and nothing pretends otherwise.",
    ]
    box_h = 24 + 11.4 * len(honest)
    draw_card(page, pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + box_h),
              bg_color=rgb("#FEF3C7"), border_color=C_GOLD)
    insert_multiline_text(page, honest, 52, y + 15, fontsize=7.9, line_spacing=11.4, color=C_DARK)
    y = section(page, y + box_h + 16, "10. FACTS A JUDGE CAN CHECK IN THE CODE")
    facts = [
        ("Seven agents", "A1 intake, A2 knowledge and graph, A3 claims, A4 policy and terminology, A5 visual, A6 adjudication, A7 correction. A3, A4 and A5 run in parallel."),
        ("Selective prediction", "Error budget alpha 0.10, at least 20 labelled examples before a category may automate, three eligible categories: FACTUAL_CLAIM, BRAND_POLICY, TONE_TERMINOLOGY."),
        ("Repair solver", "Google OR-Tools CP-SAT (ortools>=9.10), weighted for fewest edits, followed by a semantic re-verification pass."),
        ("Bounded inference", "Per review: at most 5 provider requests, 12 000 output tokens, 75 seconds wall clock - inside the free provider's daily allowance."),
        ("Verification", "238 backend tests pass; the Next.js production build compiles all 14 routes clean."),
        ("Stack", "FastAPI + SQLAlchemy 2.0 + Pydantic v2, PostgreSQL/pgvector (Supabase) or SQLite locally, Next.js 15 App Router + React 19 + TypeScript, Vercel + Render free tier."),
    ]
    for label, body in facts:
        body_lines = wrap(body, 408, fontsize=7.7)
        page.insert_text(pymupdf.Point(44, y), label, fontname="helv", fontsize=8.0, color=C_PRIMARY)
        y = insert_multiline_text(page, body_lines, 140, y, fontsize=7.7, line_spacing=11, color=C_TEXT) + 1.5

    y += 12
    page.insert_text(pymupdf.Point(40, y), "Repository: github.com/ParthSensei-tech/Argus   -   branch: development",
                     fontname="helv", fontsize=8.2, color=C_MUTED)
    page.insert_text(pymupdf.Point(40, y + 14), "Team: Parth Sakhare (lead, architecture and orchestration), Sahil Khan (backend and verification), Rohan Rathod (frontend and workflow).",
                     fontname="helv", fontsize=8.2, color=C_MUTED)


def generate_pdf(output_path="ARGUS_INTRODUCTION_AND_WALKTHROUGH.pdf"):
    doc = pymupdf.open()
    build_page_1(doc)
    build_page_2(doc)
    build_page_3(doc)
    build_page_4(doc)
    build_page_5(doc)
    build_page_6(doc)
    doc.save(output_path)
    print(f"Successfully generated {output_path} with {len(doc)} pages.")


if __name__ == "__main__":
    generate_pdf()
