import unittest
import sys
from pathlib import Path

# Add ingest directory to sys.path
INGEST_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(INGEST_DIR))

from server import smart_streamline_narrative


class TestNarrativeStreamline(unittest.TestCase):

    def setUp(self):
        self.sample_raw_transcript = (
            "Welcome to the deep dive. Today we are looking at Meta Muse. Right. "
            "Imagine waking up tomorrow, you know, grabbing your phone, checking WhatsApp. "
            "You see a message from, well, a digital intern, right? Like an actual assistant. Yeah. "
            "Exactly. And it casually informs you that while you were sleeping, it harvested your tax losses. "
            "All in the background. Right. It didn't give you advice on how to do these things. "
            "It just did them. Exactly. "
            "Meta Muse was developed within Meta Superintelligence Labs. Right. "
            "Muse drives a headless browser and parses the DOM. Precisely. "
            "If you want to secure enclave of your own to read this Meta Muse strategic analysis for yourself, "
            "you can go to our research hub at deepdive website. You can now access all of the research offline. "
            "The deep dive website is now a progressive web app. What that means is you can install it essentially as a native app. "
            "So getting back to the competitive landscape of the AI industry. "
            "Apple is structurally incapable of hosting persistent asynchronous agents right now. Correct. "
            "And it's exactly why you, the listener, should share this show. "
            "As we draw this deep dive to a close, I want to offer a synthesis. "
            "The internet was built for human eyes, but the next iteration may be built exclusively for agentic code. "
            "Once again, we want to request that you subscribe to the show on your platform of choice. "
            "Keep searching, keep the quest on, see you on the next deep dive. I am Satoshi."
        )

    def test_no_podcast_metadata_header_or_footer(self):
        """Verifies that podcast headers, NIP-23 badges, and Lightning tip footers are NOT injected."""
        output, _ = smart_streamline_narrative(
            self.sample_raw_transcript,
            title="MetaMuse Architecture",
            ep_num="247",
            lightning_addr="shutosha@primal.net"
        )
        # Should not contain podcast metadata headers
        self.assertNotIn("DeepDive Audio Intelligence", output)
        self.assertNotIn("Nostr Long-Form Publication", output)
        self.assertNotIn("NIP-23", output)

        # Should not contain crypto / sats footer
        self.assertNotIn("Connect & Support", output)
        self.assertNotIn("Lightning Tips", output)
        self.assertNotIn("shutosha@primal.net", output)
        self.assertNotIn("Generated via MD² Ingest Studio", output)

        # Must retain clean H1
        self.assertTrue(output.startswith("# **MetaMuse** Architecture") or output.startswith("# MetaMuse Architecture"))

    def test_single_word_interjections_eliminated(self):
        """Verifies that standalone interjections ('Right.', 'Exactly.', 'Yeah.', etc.) are removed."""
        output, _ = smart_streamline_narrative(self.sample_raw_transcript, title="Test")

        # Test standalone words with punctuation
        bad_interjections = [
            " Right.", " Right?", " Right!", " Exactly.", " Precisely.",
            " Correct.", " Yeah.", " Yep.", " Yes.", " Okay.", " Wow."
        ]
        for interjection in bad_interjections:
            self.assertNotIn(f"\n{interjection.strip()} ", output)
            self.assertNotIn(f" {interjection.strip()} ", output)

        # Test trailing tag question elimination
        self.assertNotIn("intern, right?", output)
        self.assertNotIn("intern, right.", output)
        self.assertIn("intern. Like an actual assistant.", output)

    def test_ruthless_promotion_and_meta_removal(self):
        """Verifies that show promotions, offline app pitches, and signoffs are completely dropped."""
        output, _ = smart_streamline_narrative(self.sample_raw_transcript, title="Test")

        # Must not contain show promos or meta talk
        self.assertNotIn("Welcome to the deep dive", output)
        self.assertNotIn("deep dive website", output)
        self.assertNotIn("progressive web app", output)
        self.assertNotIn("install it essentially as a native app", output)
        self.assertNotIn("access all of the research offline", output)
        self.assertNotIn("share this show", output)
        self.assertNotIn("subscribe to the show", output)
        self.assertNotIn("As we draw this deep dive to a close", output)
        self.assertNotIn("see you on the next deep dive", output)
        self.assertNotIn("I am Satoshi", output)
        self.assertNotIn("Promotional Note", output)

    def test_substantive_content_and_entities_preserved(self):
        """Verifies technical concepts are preserved and key entities bolded."""
        output, _ = smart_streamline_narrative(self.sample_raw_transcript, title="Test")

        self.assertIn("**Meta Superintelligence Labs**", output)
        self.assertIn("**headless browser**", output)
        self.assertIn("**DOM**", output)
        self.assertIn("The internet was built for human eyes, but the next iteration may be built exclusively for agentic code.", output)


class TestSpecFTranscribeTrigger(unittest.TestCase):
    """Spec F verification tests for the restored Transcribe Audio trigger on the Cockpit podcast tab."""

    def setUp(self):
        self.cockpit_path = INGEST_DIR / "cockpit.html"
        self.server_path = INGEST_DIR / "server.py"
        self.html = self.cockpit_path.read_text(encoding="utf-8")

    def test_v1_v2_v3_transcribe_trigger_dom_harness_and_guardrails(self):
        import json
        import re
        import subprocess

        # V1 structural check inside #source-audio-track-card
        m_card = re.search(
            r'<div class="audio-card" id="source-audio-track-card">.*?<!-- 3\. Gemini Musical Director & Pacing -->',
            self.html,
            re.DOTALL,
        )
        self.assertIsNotNone(m_card, "#source-audio-track-card must be present in ingest/cockpit.html")
        card_html = m_card.group(0)
        self.assertIn('id="native-audio-player"', card_html)
        self.assertIn('id="whisper-model-select"', card_html)
        self.assertIn('id="btn-transcribe"', card_html)
        self.assertIn('onclick="triggerWhisperTranscribe()"', card_html)
        self.assertIn('Transcribe Audio', card_html)
        self.assertIn('id="transcribe-status-text"', card_html)
        for model_opt in ('large-v3-turbo', 'small.en', 'small', 'base.en', 'base', 'medium.en'):
            self.assertIn(f'value="{model_opt}"', card_html)
        self.assertRegex(card_html, r'<option value="large-v3-turbo"[^>]*selected')

        # V3 regression checks on neighbor controls in #right-deck-narrative
        self.assertIn('onclick="setAudioSpeed(1.5)"', card_html)
        self.assertIn('id="btn-trigger-gemini-deck"', self.html)
        self.assertIn('onclick="runGeminiReview()"', self.html)
        self.assertIn('id="podcast-export-deck-card"', self.html)
        self.assertIn('onclick="renderPodcast()"', self.html)

        # V2 guardrail check on ingest/server.py: start_auto_transcription_pipeline called ONLY from POST /api/audio/transcribe
        server_src = self.server_path.read_text(encoding="utf-8")
        call_sites = [
            line.strip()
            for line in server_src.splitlines()
            if "start_auto_transcription_pipeline(" in line and not line.strip().startswith("def ")
        ]
        self.assertEqual(
            len(call_sites),
            1,
            f"start_auto_transcription_pipeline must have exactly 1 call site in ingest/server.py, found: {call_sites}",
        )

        # Extract JS functions from cockpit.html and run a Node DOM harness for V1 & V2
        def extract_fn(signature: str) -> str:
            idx = self.html.find(signature)
            self.assertNotEqual(idx, -1, f"Missing JS function: {signature}")
            brace_start = self.html.find("{", idx)
            depth = 0
            for i in range(brace_start, len(self.html)):
                ch = self.html[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return self.html[idx : i + 1]
            self.fail(f"Unbalanced braces in {signature}")

        fn_format_dur = extract_fn("function formatDuration(")
        fn_load_audio = extract_fn("async function loadAudioStatus(")
        fn_trigger_whisper = extract_fn("async function triggerWhisperTranscribe(")
        fn_render_podcast = extract_fn("function renderPodcastStudioView(")

        node_script = f"""
const elements = {{}};
function makeEl(id, extra = {{}}) {{
  const attrs = {{}};
  const el = Object.assign({{
    id,
    style: {{ display: '' }},
    innerText: '',
    innerHTML: '',
    value: '',
    src: '',
    disabled: false,
    className: '',
    dataset: {{}},
    setAttribute(k, v) {{ attrs[k] = v; }},
    getAttribute(k) {{ return attrs[k] || null; }},
    removeAttribute(k) {{ delete attrs[k]; }},
    classList: {{
      add() {{}},
      remove() {{}},
      toggle() {{}},
      contains() {{ return false; }}
    }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    load() {{}}
  }}, extra);
  elements[id] = el;
  return el;
}}

makeEl('audio-status-tag');
makeEl('audio-player-container', {{ style: {{ display: 'none' }} }});
makeEl('audio-upload-zone', {{ style: {{ display: 'block' }} }});
makeEl('audio-filename-label');
makeEl('audio-filename-display');
makeEl('native-audio-player');
makeEl('whisper-model-select', {{ value: 'large-v3-turbo' }});
makeEl('btn-transcribe', {{ innerText: '⚡ Transcribe Audio', innerHTML: '<span>⚡</span> Transcribe Audio', disabled: false }});
makeEl('transcribe-status-text');
makeEl('podcast-transcript-paper');

const window = {{ location: {{ origin: 'http://localhost:8000' }} }};
const document = {{
  getElementById(id) {{ return elements[id] || null; }},
  querySelectorAll() {{ return []; }}
}};

let selectedEpisode = {{ filename: '251.md', number: 251 }};
let activeFile = '251.md';
let currentAudioData = null;
let currentPodcastData = null;
let audioPollTimer = null;
let transcribePosts = [];
let statusResponses = [];
let confirmResult = true;
let confirmCalls = 0;
let toasts = [];
let synced = 0;

function showToast(msg, isErr) {{ toasts.push({{ msg, isErr: !!isErr }}); }}
function confirm(msg) {{ confirmCalls++; return confirmResult; }}
function setTimeout(fn, ms) {{ return 101; }}
function clearTimeout(id) {{}}
function renderNarrativeTab() {{}}
function updateTranscriptWordCount() {{}}
async function syncPodcastStudio() {{ synced++; }}

async function fetch(url, opts = {{}}) {{
  if (url.startsWith('/api/audio/status')) {{
    const next = statusResponses.shift() || {{ has_audio: true, audio_url: '/api/audio/stream?filename=251.md', audio_filename: '251.mp3', has_transcript: false, job_status: 'idle' }};
    return {{ ok: true, async json() {{ return next; }} }};
  }}
  if (url === '/api/audio/transcribe') {{
    transcribePosts.push({{ url, method: opts.method, body: JSON.parse(opts.body) }});
    return {{ ok: true, async json() {{ return {{ success: true, status: 'started', message: 'Started' }}; }} }};
  }}
  throw new Error('Unexpected fetch: ' + url);
}}

{fn_format_dur}
{fn_load_audio}
{fn_trigger_whisper}
{fn_render_podcast}

(async () => {{
  // V1: Episode 251 state (251.mp3 present, no transcript yet)
  currentPodcastData = {{ episode: '251', has_audio: true, has_transcription: false, words_count: 0, words: [], cuts: [] }};
  statusResponses.push({{ has_audio: true, audio_url: '/api/audio/stream?filename=251.md', audio_filename: '251.mp3', has_transcript: false, job_status: 'idle' }});
  await loadAudioStatus('251.md');
  renderPodcastStudioView(currentPodcastData);

  const v1 = {{
    btnExists: !!document.getElementById('btn-transcribe'),
    selectExists: !!document.getElementById('whisper-model-select'),
    btnDisabled: document.getElementById('btn-transcribe').disabled,
    btnHtml: document.getElementById('btn-transcribe').innerHTML,
    selectValue: document.getElementById('whisper-model-select').value,
    statusTag: document.getElementById('audio-status-tag').innerText,
    playerDisplay: document.getElementById('audio-player-container').style.display,
    emptyStateHtml: document.getElementById('podcast-transcript-paper').innerHTML,
    autoPostsOnLoad: transcribePosts.length
  }};

  // V2a: Click Transcribe Audio on Episode 251 (no existing transcript -> no confirm prompt, immediate POST + progress)
  // Note: triggerWhisperTranscribe calls loadAudioStatus('251.md') on data.success, so queue the processing status response
  statusResponses.push({{
    has_audio: true,
    audio_filename: '251.mp3',
    has_transcript: false,
    job_status: 'processing',
    job_progress: 'Auto-transcribing 251.mp3 with faster-whisper (large-v3-turbo)...'
  }});
  await triggerWhisperTranscribe();
  const duringProcessingStatus = document.getElementById('transcribe-status-text').innerText;
  const duringProcessingBtnHtml = document.getElementById('btn-transcribe').innerHTML;
  const duringProcessingDisabled = document.getElementById('btn-transcribe').disabled;

  // V2b: Poll when job finishes (has_transcript: true, job_status: 'done')
  statusResponses.push({{
    has_audio: true,
    audio_filename: '251.mp3',
    has_transcript: true,
    job_status: 'done'
  }});
  await loadAudioStatus('251.md');
  const afterDoneStatus = document.getElementById('transcribe-status-text').innerText;
  const afterDoneBtnHtml = document.getElementById('btn-transcribe').innerHTML;
  const afterDoneDisabled = document.getElementById('btn-transcribe').disabled;

  // V2c: Re-transcribe confirmation when has_transcription is true
  currentPodcastData = {{ episode: '251', has_audio: true, has_transcription: true, words_count: 3967, words: [{{word: 'hello', start: 0, end: 0.5}}], cuts: [] }};
  confirmResult = false;
  const postsBeforeCancel = transcribePosts.length;
  await triggerWhisperTranscribe();
  const postsAfterCancel = transcribePosts.length;

  confirmResult = true;
  statusResponses.push({{
    has_audio: true,
    audio_filename: '251.mp3',
    has_transcript: true,
    job_status: 'processing',
    job_progress: 'Auto-transcribing 251.mp3 with faster-whisper (large-v3-turbo)...'
  }});
  await triggerWhisperTranscribe();
  const postsAfterConfirm = transcribePosts.length;

  console.log(JSON.stringify({{
    v1,
    v2: {{
      transcribePosts,
      duringProcessingStatus,
      duringProcessingBtnHtml,
      duringProcessingDisabled,
      afterDoneStatus,
      afterDoneBtnHtml,
      afterDoneDisabled,
      confirmCalls,
      postsBeforeCancel,
      postsAfterCancel,
      postsAfterConfirm
    }}
  }}));
}})();
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"Node harness failed:\n{proc.stderr}")
        res = json.loads(proc.stdout.strip())

        # Assert V1
        self.assertTrue(res["v1"]["btnExists"])
        self.assertTrue(res["v1"]["selectExists"])
        self.assertFalse(res["v1"]["btnDisabled"])
        self.assertIn("Transcribe Audio", res["v1"]["btnHtml"])
        self.assertEqual(res["v1"]["selectValue"], "large-v3-turbo")
        self.assertEqual(res["v1"]["statusTag"], "Ready")
        self.assertEqual(res["v1"]["playerDisplay"], "flex")
        self.assertIn("Source Audio (Audio Track) card", res["v1"]["emptyStateHtml"])
        self.assertIn("⚡ Transcribe Audio", res["v1"]["emptyStateHtml"])
        self.assertEqual(res["v1"]["autoPostsOnLoad"], 0, "Loading status must NEVER auto-trigger transcription")

        # Assert V2
        self.assertEqual(res["v2"]["transcribePosts"][0]["body"], {"filename": "251.md", "model": "large-v3-turbo"})
        self.assertTrue(res["v2"]["duringProcessingDisabled"])
        self.assertIn("Transcribing...", res["v2"]["duringProcessingBtnHtml"])
        self.assertIn("⏳ Auto-transcribing 251.mp3 with faster-whisper (large-v3-turbo)...", res["v2"]["duringProcessingStatus"])
        self.assertFalse(res["v2"]["afterDoneDisabled"])
        self.assertIn("Transcribe Audio", res["v2"]["afterDoneBtnHtml"])
        self.assertIn("✅ Word transcript & stings ready!", res["v2"]["afterDoneStatus"])
        self.assertEqual(res["v2"]["confirmCalls"], 2)
        self.assertEqual(res["v2"]["postsAfterCancel"], res["v2"]["postsBeforeCancel"])
        self.assertEqual(res["v2"]["postsAfterConfirm"], res["v2"]["postsBeforeCancel"] + 1)


class TestSpecFMdbookAndMempoolDedup(unittest.TestCase):
    """Spec F (Parts B + C): mdbook status port probe + SUMMARY.md parse/sync deduplication & 251 template placement."""

    def test_v3_mdserve_status_probes_port_and_logs_bind_failure(self):
        import io
        import socket
        from contextlib import redirect_stdout
        from unittest import mock
        import server

        # Pick an ephemeral localhost port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
            probe_sock.bind(("127.0.0.1", 0))
            free_port = probe_sock.getsockname()[1]

        # 1. Live process handle WITHOUT port listening -> is_mdserve_running MUST return False
        fake_alive_proc = mock.MagicMock()
        fake_alive_proc.poll.return_value = None  # process is alive
        old_proc = server.mdserve_process
        try:
            server.mdserve_process = fake_alive_proc
            self.assertFalse(
                server.is_mdserve_running(port=free_port),
                "is_mdserve_running must return False when process is alive but port is not listening",
            )

            # 2. When a TCP server is actually listening on the port -> is_mdserve_running returns True
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", free_port))
                listener.listen(1)
                self.assertTrue(
                    server.is_mdserve_running(port=free_port),
                    "is_mdserve_running must return True when port is listening",
                )

            # 3. _ensure_mdserve_running logs failure (not DEVNULL silence) and reports state='failed' when mdbook exits with an error
            server.mdserve_process = None

            def _failing_popen(cmd, cwd=None, stdout=None, stderr=None):
                if stdout is not None:
                    stdout.write('ERROR Summary parsing failed: Duplicate file in SUMMARY.md: "_mathematics-of-cognition.md"\n')
                    stdout.flush()
                m_proc = mock.MagicMock()
                m_proc.poll.return_value = 101
                m_proc.returncode = 101
                return m_proc

            buf = io.StringIO()
            with mock.patch.object(server, "_summary_needs_heal", return_value=False), \
                 mock.patch("subprocess.Popen", side_effect=_failing_popen), \
                 redirect_stdout(buf):
                ok, err = server._ensure_mdserve_running(port=free_port, wait_timeout=0.3)

            self.assertFalse(ok)
            self.assertIn("Duplicate file in SUMMARY.md", err)
            self.assertEqual(server._suite_state["docs"]["state"], "failed")
            self.assertIn("Failed to start Docs", buf.getvalue())
            self.assertIn("Duplicate file in SUMMARY.md", buf.getvalue())
        finally:
            server.mdserve_process = old_proc

    def test_v4_summary_parse_and_sync_deduplicate_and_place_251_in_template(self):
        import tempfile
        from unittest import mock
        import server

        duplicated_summary = """# Summary

- [deepDive](./cover.md)

- [mempool](mempool.md)
    - [Mathematics of Cognition](_mathematics-of-cognition.md)
    - [Bitcoin Core Architecture](_bitcoin-core-architecture.md)
    - [A Quark is a Photon!](_quarks-as-photons-in-3d-space.md)
    - [Mathematics of Cognition](_mathematics-of-cognition.md)
    - [Intension and the Active Attention](_attention-as-ai-economic-engine.md)
    - [Bitcoin Core Architecture](_bitcoin-core-architecture.md)
    - [A Quark is a Photon!](_quarks-as-photons-in-3d-space.md)
    - [Mathematics of Cognition](_mathematics-of-cognition.md)
    - [Bitcoin Core Architecture](_bitcoin-core-architecture.md)

- [template](template.md)
    - [250 : What Exactly is Infinity?](250.md)
    - [249 : What Exactly is Reality](249.md)
    - [250 : What Exactly is Infinity?](250.md)

- [chain](chain.md)
    - [Block 2 (221 - 240)](block2.md)
        - [240 : The Physics of Value](240.md)
"""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_src = td_path / "src"
            fake_ingest = td_path / "ingest"
            fake_src.mkdir(parents=True)
            fake_ingest.mkdir(parents=True)
            fake_summary = fake_src / "SUMMARY.md"
            fake_summary.write_text(duplicated_summary, encoding="utf-8")

            # Create draft files and mined 251.md in fake_src
            (fake_src / "_mathematics-of-cognition.md").write_text("# Mathematics of Cognition\n", encoding="utf-8")
            (fake_src / "_bitcoin-core-architecture.md").write_text("# Bitcoin Core Architecture\n", encoding="utf-8")
            (fake_src / "_quarks-as-photons-in-3d-space.md").write_text("# A Quark is a Photon!\n", encoding="utf-8")
            (fake_src / "251.md").write_text(
                "# 251 : Intension and the Active Attention\n\n<!-- SIDEBAR_TITLE: Intension and the Active Attention -->\n\nBody\n",
                encoding="utf-8",
            )
            (fake_src / "250.md").write_text("# 250 : What Exactly is Infinity?\n", encoding="utf-8")
            (fake_src / "249.md").write_text("# 249 : What Exactly is Reality\n", encoding="utf-8")
            (fake_src / "240.md").write_text("# 240 : The Physics of Value\n", encoding="utf-8")

            fake_files = {p.name for p in fake_src.glob("*.md")}
            with mock.patch.object(server, "SRC_DIR", fake_src), \
                 mock.patch.object(server, "SUMMARY_FILE", fake_summary), \
                 mock.patch.object(server, "INGEST_DIR", fake_ingest), \
                 mock.patch.object(server, "build_fast_indices", return_value=(fake_files, set(), {})), \
                 mock.patch.object(server, "regenerate_episodes_manifest", return_value=[]):

                mempool, template, chain, next_num = server.parse_summary_structure()

                # 1. C1: Mempool has each draft exactly once (first occurrence kept) and excludes 251's ghost draft
                self.assertEqual(
                    [m["filename"] for m in mempool],
                    [
                        "_mathematics-of-cognition.md",
                        "_bitcoin-core-architecture.md",
                        "_quarks-as-photons-in-3d-space.md",
                    ],
                )
                # 2. C3: 251 is in Block Template as #251 ahead of #250 and #249 (each once)
                self.assertEqual(
                    [(t["number"], t["filename"], t["title"]) for t in template],
                    [
                        (251, "251.md", "251 : Intension and the Active Attention"),
                        (250, "250.md", "250 : What Exactly is Infinity?"),
                        (249, "249.md", "249 : What Exactly is Reality"),
                    ],
                )
                self.assertEqual(next_num, 252)

                # 3. C2: sync_summary_file rewrites SUMMARY.md WITHOUT duplicates and preserves idempotency on repeated syncs
                server.sync_summary_file(mempool, template)
                server.sync_summary_file(mempool, template)
                written = fake_summary.read_text(encoding="utf-8")
                self.assertEqual(written.count("(_mathematics-of-cognition.md)"), 1)
                self.assertEqual(written.count("(_bitcoin-core-architecture.md)"), 1)
                self.assertEqual(written.count("(_quarks-as-photons-in-3d-space.md)"), 1)
                self.assertEqual(written.count("(_attention-as-ai-economic-engine.md)"), 0)
                self.assertEqual(written.count("(251.md)"), 1)
                self.assertEqual(written.count("(250.md)"), 1)
                self.assertEqual(written.count("(249.md)"), 1)
                self.assertEqual(written.count("(240.md)"), 1)


class TestSpecFResearchTabMdbookAndDissemination(unittest.TestCase):
    """Spec F (Parts A–E): Research tab mdBook iframe, parallel rendering & PREVIEW button removal, down-state, and Dissemination panel."""

    def setUp(self):
        self.cockpit_path = INGEST_DIR / "cockpit.html"
        self.server_path = INGEST_DIR / "server.py"
        self.html = self.cockpit_path.read_text(encoding="utf-8")
        self.server_src = self.server_path.read_text(encoding="utf-8")

    def test_v1_v2_v3_v4_v7_research_tab_mdbook_and_dissemination(self):
        import json
        import re
        import subprocess

        # V1 & V3 code-level assertions: parallel rendering & PREVIEW button deleted; Mine, Push, left/right panes, Narrative tab preserved
        self.assertNotIn("buildInfographicCarouselHtml", self.html)
        self.assertNotIn("renderMarkdownInPreview", self.html)
        self.assertNotIn("VIDEO_STRIP_START", self.html)
        self.assertNotIn("btn-serve", self.html)
        self.assertNotIn("toggleMdServe", self.html)
        self.assertIn('id="btn-lock"', self.html)
        self.assertIn('onclick="triggerMine()"', self.html)
        self.assertIn('id="btn-push"', self.html)
        self.assertIn('onclick="triggerPush()"', self.html)
        self.assertIn('id="left-pane"', self.html)
        self.assertIn('id="right-pane"', self.html)
        self.assertIn("function buildSyndicationAndWalletHtml(", self.html)
        self.assertIn("function renderNarrativeTab(", self.html)

        # V7 structural check: Dissemination panel exists in #right-deck-research ONLY (not in #right-deck-narrative)
        m_res_deck = re.search(
            r'<div class="right-deck-section active" id="right-deck-research">.*?<!-- SECTION 2: PODCAST GENERATION DECK',
            self.html,
            re.DOTALL,
        )
        self.assertIsNotNone(m_res_deck)
        res_deck_html = m_res_deck.group(0)
        self.assertIn('id="dissemination-panel-card"', res_deck_html)
        self.assertIn('id="dissemination-web-link"', res_deck_html)
        self.assertIn('id="dissemination-listen-list"', res_deck_html)

        # V3 server-side check on /api/mdserve: 'ensure' and 'stop' present, 'toggle' removed
        m_mdserve = re.search(
            r'if path == "/api/mdserve":.*?return',
            self.server_src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_mdserve)
        mdserve_block = m_mdserve.group(0)
        self.assertIn('"ensure"', mdserve_block)
        self.assertIn('"stop"', mdserve_block)
        self.assertNotIn('"toggle"', mdserve_block)

        # Extract JS functions and run Node DOM harness for V1, V2, V4, V7
        def extract_fn(signature: str) -> str:
            idx = self.html.find(signature)
            self.assertNotEqual(idx, -1, f"Missing JS function: {signature}")
            brace_start = self.html.find("{", idx)
            depth = 0
            for i in range(brace_start, len(self.html)):
                ch = self.html[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return self.html[idx : i + 1]
            self.fail(f"Unbalanced braces in {signature}")

        fn_sched_poll = extract_fn("function scheduleMdbookStartingPoll(")
        fn_get_url = extract_fn("function getMdbookEpisodeUrl(")
        fn_render_mdbook = extract_fn("function renderResearchMdbookView(")
        fn_ensure_mdbook = extract_fn("async function ensureMdbookServe(")
        fn_fmt_disp = extract_fn("function formatDisseminationDisplayUrl(")
        fn_render_diss = extract_fn("function renderDisseminationPanel(")
        fn_load_diss = extract_fn("async function loadDisseminationPanel(")
        fn_load_ep = extract_fn("async function loadEpisode(")

        node_script = f"""
const elements = {{}};
function makeEl(id, extra = {{}}) {{
  const attrs = {{}};
  const el = Object.assign({{
    id,
    style: {{ display: '' }},
    innerText: '',
    innerHTML: '',
    value: '',
    src: '',
    href: '',
    disabled: false,
    scrollTop: 0,
    parentElement: null,
    setAttribute(k, v) {{ attrs[k] = v; if (k === 'src') this.src = v; if (k === 'href') this.href = v; }},
    getAttribute(k) {{ return attrs[k] !== undefined ? attrs[k] : (k === 'src' ? this.src : (k === 'href' ? this.href : null)); }},
  }}, extra);
  elements[id] = el;
  return el;
}}

makeEl('paper-sheet');
makeEl('current-preview-file');
makeEl('preview-words');
makeEl('narrative-h1');
makeEl('media-tab-title');
makeEl('current-stage-tag');
makeEl('btn-lock');
makeEl('btn-demote');
makeEl('gdrive-mempool-warning');
makeEl('tab-view-research');
makeEl('tab-view-narrative');
makeEl('dissemination-ep-title');
makeEl('dissemination-web-link');
makeEl('dissemination-web-url-text');
makeEl('dissemination-listen-list');
makeEl('btn-start-mdbook');

const window = {{
  location: {{ hash: '' }},
  history: {{ replaceState(a, b, h) {{ window.location.hash = h; }} }}
}};
const localStorage = {{
  getItem() {{ return null; }},
  setItem() {{}}
}};
const document = {{
  getElementById(id) {{
    if (id === 'mdbook-research-iframe') {{
      const sheetHtml = elements['paper-sheet'].innerHTML || '';
      const m = sheetHtml.match(/id="mdbook-research-iframe"[^>]*src="([^"]+)"/);
      if (m) {{
        if (!elements['mdbook-research-iframe']) {{
          makeEl('mdbook-research-iframe', {{ parentElement: elements['paper-sheet'] }});
          elements['mdbook-research-iframe'].src = m[1];
          elements['mdbook-research-iframe'].setAttribute('src', m[1]);
        }}
        elements['mdbook-research-iframe'].parentElement = elements['paper-sheet'];
        return elements['mdbook-research-iframe'];
      }}
      return null;
    }}
    return elements[id] || null;
  }}
}};

function escapeHtml(s) {{
  return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}}
let selectedEpisode = null;
let currentStatus = {{ is_serving: true, mdserve_state: 'running', mdserve_error: '' }};
let currentAudioData = null;
let _mdbookPollTimer = null;
let toasts = [];
let mdservePosts = [];
let statusQueue = [];
let podcastUrlsByFile = {{
  '251.md': {{
    success: true,
    filename: '251.md',
    episode: '251',
    has_podcast_urls: true,
    web_url: 'https://deepdive.shutri.com/251.html',
    platforms: {{
      spotify: 'https://open.spotify.com/episode/2tBjjAeAcEkM5b7AkXfWeW',
      apple_podcasts: 'https://podcasts.apple.com/us/podcast/deep-dive-with-gemini/id1844532251',
      fountain: 'https://fountain.fm/show/7LBvZT6ffpGyubvk8aSF',
      youtube_music: 'https://music.youtube.com'
    }}
  }},
  '250.md': {{
    success: true,
    filename: '250.md',
    episode: '250',
    has_podcast_urls: false,
    web_url: 'https://deepdive.shutri.com/250.html',
    platforms: {{}}
  }},
  '_mathematics-of-cognition.md': {{
    success: true,
    filename: '_mathematics-of-cognition.md',
    episode: 'mathematics-of-cognition',
    has_podcast_urls: false,
    web_url: 'https://deepdive.shutri.com/_mathematics-of-cognition.html',
    platforms: {{}}
  }}
}};
let episodesByFile = {{
  '250.md': {{ filename: '250.md', title: '250 : What Exactly is Infinity?', word_count: 3200, is_draft: false, content: '# 250' }},
  '251.md': {{ filename: '251.md', title: '251 : Intension and the Active Attention', word_count: 3967, is_draft: false, content: '# 251' }},
  '_mathematics-of-cognition.md': {{ filename: '_mathematics-of-cognition.md', title: 'Mathematics of Cognition', word_count: 2800, is_draft: true, content: '# Draft' }}
}};

function showToast(msg, isErr) {{ toasts.push({{ msg, isErr: !!isErr }}); }}
function loadAudioStatus() {{}}
function syncPodcastStudio() {{}}
function updateResearchAstMetrics() {{}}
function loadDdmaStatus() {{}}
function renderNarrativeTab() {{}}
function renderLedgerTree() {{}}
function setTimeout() {{}}

async function fetch(url, opts = {{}}) {{
  if (url.startsWith('/api/episode?filename=')) {{
    const fn = decodeURIComponent(url.split('filename=')[1]);
    return {{ ok: true, async json() {{ return episodesByFile[fn]; }} }};
  }}
  if (url.startsWith('/api/episode/podcast_urls?filename=')) {{
    const fn = decodeURIComponent(url.split('filename=')[1]);
    return {{ ok: true, async json() {{ return podcastUrlsByFile[fn]; }} }};
  }}
  if (url === '/api/mdserve') {{
    const body = JSON.parse(opts.body);
    mdservePosts.push(body);
    const nextSt = statusQueue[0] || {{ is_serving: true, mdserve_error: '' }};
    return {{ ok: true, async json() {{ return {{ success: nextSt.is_serving, is_serving: nextSt.is_serving, error: nextSt.mdserve_error }}; }} }};
  }}
  if (url === '/api/status') {{
    const nextSt = statusQueue.shift() || {{ is_serving: true, mdserve_error: '' }};
    return {{ ok: true, async json() {{ return nextSt; }} }};
  }}
  throw new Error('Unexpected URL: ' + url);
}}

{fn_sched_poll}
{fn_get_url}
{fn_render_mdbook}
{fn_ensure_mdbook}
{fn_fmt_disp}
{fn_render_diss}
{fn_load_diss}
{fn_load_ep}

(async () => {{
  // V1: Load episode 250.md when book is serving
  await loadEpisode('250.md');
  const v1Sheet = elements['paper-sheet'].innerHTML;
  const v1DissWeb = elements['dissemination-web-link'].href;
  const v1DissListen = elements['dissemination-listen-list'].innerHTML;

  // V2a: Switch to numbered episode 251.md (with podcast_urls.json present)
  await loadEpisode('251.md');
  const v2Iframe251 = document.getElementById('mdbook-research-iframe').src;
  const v7Title251 = elements['dissemination-ep-title'].innerText;
  const v7Web251 = elements['dissemination-web-link'].href;
  const v7Listen251 = elements['dissemination-listen-list'].innerHTML;

  // V2b: Switch to mempool draft _mathematics-of-cognition.md
  await loadEpisode('_mathematics-of-cognition.md');
  const v2IframeDraft = document.getElementById('mdbook-research-iframe').src;
  const v7WebDraft = elements['dissemination-web-link'].href;

  // V4a: Book is down (is_serving: false) -> clear down-state with reason and "Start the book" button
  delete elements['mdbook-research-iframe'];
  currentStatus = {{ is_serving: false, mdserve_error: 'Port 3000 did not respond' }};
  await loadEpisode('250.md');
  const v4DownHtml = elements['paper-sheet'].innerHTML;

  // V4b: Failed start -> reports failure, never claims running
  statusQueue.push({{ is_serving: false, mdserve_error: 'mdbook build error' }});
  await ensureMdbookServe();
  const v4FailedHtml = elements['paper-sheet'].innerHTML;

  // V4c: Successful start ({{action: 'ensure'}}) -> loads embedded book page
  statusQueue.push({{ is_serving: true, mdserve_error: '' }});
  await ensureMdbookServe();
  const v4RecoveredHtml = elements['paper-sheet'].innerHTML;

  console.log(JSON.stringify({{
    v1Sheet,
    v1DissWeb,
    v1DissListen,
    v2Iframe251,
    v2IframeDraft,
    v7Title251,
    v7Web251,
    v7Listen251,
    v7WebDraft,
    v4DownHtml,
    v4FailedHtml,
    v4RecoveredHtml,
    mdservePosts
  }}));
}})();
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"Node harness failed:\n{proc.stderr}")
        res = json.loads(proc.stdout.strip())

        # Assert V1
        self.assertIn('<iframe id="mdbook-research-iframe" src="http://localhost:3000/250.html"', res["v1Sheet"])
        self.assertEqual(res["v1DissWeb"], "https://deepdive.shutri.com/250.html")
        self.assertIn("Podcast links not yet published", res["v1DissListen"])

        # Assert V2
        self.assertEqual(res["v2Iframe251"], "http://localhost:3000/251.html")
        self.assertEqual(res["v2IframeDraft"], "http://localhost:3000/_mathematics-of-cognition.html")

        # Assert V4
        self.assertIn("The book is not serving on localhost:3000", res["v4DownHtml"])
        self.assertIn("Port 3000 did not respond", res["v4DownHtml"])
        self.assertIn("Start the book", res["v4DownHtml"])
        self.assertNotIn("<iframe", res["v4DownHtml"])
        self.assertIn("mdbook build error", res["v4FailedHtml"])
        self.assertNotIn("<iframe", res["v4FailedHtml"])
        self.assertIn('<iframe id="mdbook-research-iframe" src="http://localhost:3000/250.html"', res["v4RecoveredHtml"])
        self.assertEqual(res["mdservePosts"], [{"action": "ensure"}, {"action": "ensure"}])

        # Assert V7
        self.assertEqual(res["v7Title251"], "251 : Intension and the Active Attention")
        self.assertEqual(res["v7Web251"], "https://deepdive.shutri.com/251.html")
        self.assertIn("https://open.spotify.com/episode/2tBjjAeAcEkM5b7AkXfWeW", res["v7Listen251"])
        self.assertIn("Spotify", res["v7Listen251"])
        self.assertIn("Apple Podcasts", res["v7Listen251"])
        self.assertIn("Fountain", res["v7Listen251"])
        self.assertIn("YouTube Music", res["v7Listen251"])
        self.assertIn("text-overflow: ellipsis", res["v7Listen251"])
        self.assertEqual(res["v7WebDraft"], "https://deepdive.shutri.com/_mathematics-of-cognition.html")


class TestSpecFIvMdbookServeTimeoutAndStartingState(unittest.TestCase):
    """Spec F IV (Issue 158): 60s wait_timeout, never kill a still-building mdbook process, starting-vs-failed state in Research tab."""

    def test_f1_f2_f3_timeout_leaves_live_process_building_and_ui_distinguishes_starting_from_failed(self):
        import inspect
        import json
        import re
        import socket
        import subprocess
        from unittest import mock
        import server

        # F1: Verify default wait_timeout is 60.0s (>= 2x measured cold serve bind time of 12.23s)
        sig = inspect.signature(server._ensure_mdserve_running)
        self.assertEqual(sig.parameters["wait_timeout"].default, 60.0)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            free_port = s.getsockname()[1]

        class FakeBuildingPopen:
            """Simulates an mdbook serve process that is still building (poll() is None)."""
            def __init__(self, *args, **kwargs):
                self.returncode = None
                self.terminated = False
                self.killed = False

            def poll(self):
                return self.returncode

            def terminate(self):
                self.terminated = True
                self.returncode = -15

            def kill(self):
                self.killed = True
                self.returncode = -9

            def wait(self, timeout=None):
                return self.returncode

        old_proc = server.mdserve_process
        try:
            server.mdserve_process = None
            spawned = []

            def fake_popen(*args, **kwargs):
                p = FakeBuildingPopen(*args, **kwargs)
                spawned.append(p)
                return p

            # F2a: When wait_timeout expires and process is still alive (poll() is None),
            # _ensure_mdserve_running must NOT terminate it, must set state="starting" with error="", and return (False, "").
            with mock.patch("subprocess.Popen", side_effect=fake_popen):
                ok, err = server._ensure_mdserve_running(port=free_port, wait_timeout=0.1)

            self.assertFalse(ok)
            self.assertEqual(err, "")
            self.assertEqual(len(spawned), 1)
            self.assertFalse(spawned[0].terminated, "Still-building mdbook process must NOT be terminated on timeout")
            self.assertFalse(spawned[0].killed, "Still-building mdbook process must NOT be killed on timeout")
            self.assertIs(server.mdserve_process, spawned[0])
            self.assertEqual(server._suite_state["docs"]["state"], "starting")
            self.assertEqual(server._suite_state["docs"]["error"], "")

            # F2b: Calling _ensure_mdserve_running again while the previous process is still alive and building
            # must NOT terminate it or spawn a second process; it waits on the existing process.
            with mock.patch("subprocess.Popen", side_effect=fake_popen):
                ok2, err2 = server._ensure_mdserve_running(port=free_port, wait_timeout=0.1)

            self.assertFalse(ok2)
            self.assertEqual(err2, "")
            self.assertEqual(len(spawned), 1, "Must reuse the live building process instead of spawning a duplicate")
            self.assertFalse(spawned[0].terminated)
            self.assertEqual(server._suite_state["docs"]["state"], "starting")

            # F2c: _get_docs_state and get_suite_status keep state="starting" (never "failed") while process is alive
            docs_entry = server._get_docs_state(port=free_port)
            self.assertEqual(docs_entry["state"], "starting")
            self.assertEqual(docs_entry["error"], "")

            # F2d: Once the port binds, is_mdserve_running and _get_docs_state transition to "running"
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", free_port))
                listener.listen(1)
                self.assertTrue(server.is_mdserve_running(port=free_port))
                docs_running = server._get_docs_state(port=free_port)
                self.assertEqual(docs_running["state"], "running")
                self.assertEqual(docs_running["error"], "")

            # F2e: If the process actually exits (poll() is not None) and port is closed, state becomes "failed"
            spawned[0].returncode = 101
            docs_failed = server._get_docs_state(port=free_port)
            self.assertEqual(docs_failed["state"], "failed")
            self.assertIn("101", docs_failed["error"])
        finally:
            server._cleanup_mdserve_log()
            server.mdserve_process = old_proc

        # F3: Node DOM harness verifying Research tab shows "The book is starting…" (no Start button, no failure down-state)
        # while mdserve_state === 'starting', transitions to <iframe> when is_serving becomes true,
        # and shows the failure down-state ("The book is not serving on localhost:3000" + "Start the book") ONLY when failed.
        html_src = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")

        def extract_fn(signature: str) -> str:
            idx = html_src.find(signature)
            self.assertNotEqual(idx, -1, f"Missing JS function: {signature}")
            brace_start = html_src.find("{", idx)
            depth = 0
            for i in range(brace_start, len(html_src)):
                ch = html_src[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return html_src[idx : i + 1]
            self.fail(f"Unbalanced braces in {signature}")

        fn_sched_poll = extract_fn("function scheduleMdbookStartingPoll(")
        fn_get_url = extract_fn("function getMdbookEpisodeUrl(")
        fn_render_mdbook = extract_fn("function renderResearchMdbookView(")
        fn_ensure_mdbook = extract_fn("async function ensureMdbookServe(")

        node_script = f"""
const elements = {{
  'paper-sheet': {{ innerHTML: '', style: {{}} }}
}};
const document = {{
  getElementById(id) {{ return elements[id] || null; }}
}};
function escapeHtml(s) {{
  return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}}
let selectedEpisode = {{ filename: '250.md', title: '250 : What Exactly is Infinity?' }};
let currentStatus = {{ is_serving: false, mdserve_state: 'starting', mdserve_error: '' }};
let _mdbookPollTimer = null;
let pollScheduled = 0;
let toasts = [];
let statusQueue = [];
function showToast(msg, isErr) {{ toasts.push({{ msg, isErr: !!isErr }}); }}
function setTimeout(fn, ms) {{ pollScheduled += 1; return 1; }}
async function fetchStatus() {{}}
async function fetch(url, opts = {{}}) {{
  if (url === '/api/mdserve') {{
    const st = statusQueue[0] || {{ is_serving: false, mdserve_state: 'starting', mdserve_error: '' }};
    return {{ ok: true, async json() {{ return {{ success: st.mdserve_state !== 'failed', is_serving: st.is_serving, state: st.mdserve_state, mdserve_state: st.mdserve_state, error: st.mdserve_error }}; }} }};
  }}
  if (url === '/api/status') {{
    const st = statusQueue.shift() || {{ is_serving: false, mdserve_state: 'starting', mdserve_error: '' }};
    return {{ ok: true, async json() {{ return st; }} }};
  }}
  throw new Error('Unexpected URL: ' + url);
}}
{fn_sched_poll}
{fn_get_url}
{fn_render_mdbook}
{fn_ensure_mdbook}

(async () => {{
  // 1. While starting (is_serving: false, mdserve_state: 'starting', mdserve_error: ''):
  renderResearchMdbookView(selectedEpisode);
  const startingHtml = elements['paper-sheet'].innerHTML;

  // 2. When status poll reports is_serving: true:
  currentStatus = {{ is_serving: true, mdserve_state: 'running', mdserve_error: '' }};
  renderResearchMdbookView(selectedEpisode);
  const servingHtml = elements['paper-sheet'].innerHTML;

  // 3. When mdbook actually fails (mdserve_state: 'failed', mdserve_error: 'mdbook serve exited with code 101'):
  currentStatus = {{ is_serving: false, mdserve_state: 'failed', mdserve_error: 'mdbook serve exited with code 101' }};
  renderResearchMdbookView(selectedEpisode);
  const failedHtml = elements['paper-sheet'].innerHTML;

  // 4. Pressing "Start the book" whenensure returns state='starting' (still building) keeps starting view, no failure toast:
  toasts = [];
  statusQueue.push({{ is_serving: false, mdserve_state: 'starting', mdserve_error: '' }});
  await ensureMdbookServe();
  const afterEnsureStartingHtml = elements['paper-sheet'].innerHTML;
  const startingToasts = [...toasts];

  console.log(JSON.stringify({{
    startingHtml,
    servingHtml,
    failedHtml,
    afterEnsureStartingHtml,
    startingToasts,
    pollScheduled
  }}));
}})();
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"Node harness failed:\n{proc.stderr}")
        res = json.loads(proc.stdout.strip())

        # Starting state shows "The book is starting…", no Start button, no failure heading
        self.assertIn("The book is starting", res["startingHtml"])
        self.assertNotIn("The book is not serving on localhost:3000", res["startingHtml"])
        self.assertNotIn("btn-start-mdbook", res["startingHtml"])
        self.assertGreaterEqual(res["pollScheduled"], 1)

        # Serving state loads iframe
        self.assertIn('<iframe id="mdbook-research-iframe" src="http://localhost:3000/250.html"', res["servingHtml"])

        # Failed state shows down-state with exit reason + Start button
        self.assertIn("The book is not serving on localhost:3000", res["failedHtml"])
        self.assertIn("mdbook serve exited with code 101", res["failedHtml"])
        self.assertIn("btn-start-mdbook", res["failedHtml"])

        # Pressing Start while build takes longer than initial poll keeps starting state without failure toast
        self.assertIn("The book is starting", res["afterEnsureStartingHtml"])
        self.assertNotIn("The book is not serving on localhost:3000", res["afterEnsureStartingHtml"])
        self.assertEqual(res["startingToasts"], [])


if __name__ == '__main__':
    unittest.main()
