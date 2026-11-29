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


if __name__ == '__main__':
    unittest.main()
