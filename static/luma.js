/* Lightweight interactions; promotional examples never invoke or imitate live inference. */
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
const terminalNotes = {
    talk: 'Hold Talk to answer. Hold Replay + Next to ask a question. Illustrated interaction only.',
    replay: 'Replay repeats the active or last spoken prompt. Each seat keeps its own audio stream.',
    next: 'Next advances playback, or confirms a recognized answer when confirmation is pending.'
};
document.querySelectorAll('[data-terminal]').forEach(button => button.addEventListener('click', () => {
    document.querySelectorAll('[data-terminal]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    document.getElementById('terminal-note').textContent = terminalNotes[button.dataset.terminal];
    document.getElementById('seat-light-a').setAttribute('fill', button.dataset.terminal === 'talk' ? '#ff9b32' : '#5536d8');
}));
const summaries = ['Begin with material your educator trusts.', 'Find your academic starting point in your language.',
    'Practice the concept. Ask for help when you need it.', 'Build the foundation, then try a fresh problem.'];
function journeyStep(index) {
    document.querySelectorAll('[data-step]').forEach((item, i) => {
        item.classList.toggle('active', i === index);
        item.querySelector('button').setAttribute('aria-pressed', String(i === index));
    });
    document.getElementById('journey-number').textContent = String(index + 1).padStart(2, '0');
    document.getElementById('journey-summary').textContent = summaries[index];
    document.querySelector('.journey-progress').style.strokeDashoffset = String(666 * (1 - (index + 1) / 4));
}
const steps = document.querySelectorAll('[data-step]');
steps.forEach((item, index) => item.querySelector('button').addEventListener('click', () => journeyStep(index)));
if (steps.length) {
    journeyStep(0);
    if ('IntersectionObserver' in window && !reducedMotion) {
        const observer = new IntersectionObserver(entries => {
            const visible = entries.filter(entry => entry.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
            if (visible) journeyStep(Number(visible.target.dataset.step));
        }, {rootMargin: '-15% 0px -35% 0px', threshold: [.2, .6]});
        steps.forEach(item => observer.observe(item));
    }
}
const architecture = {
    qwen: ['Qwen · local reasoning', 'Qwen3.5-2B drafts lessons and practice questions together, grades semantic answers and prepares hints. A separate structured review checks generated content before publication.'],
    nllb: ['NLLB · offline translation', 'NLLB-200 Distilled 600M translates between the learner language and canonical English reasoning. Configured numerical expressions are checked, and lesson translations are cached. Language quality still needs human review.'],
    whisper: ['Whisper · speech recognition', 'Whisper converts a learner’s recording into text locally. Recognized answers are read back for confirmation. Unclear speech should lead to a retry, not a lower academic score.'],
    piper: ['Piper · spoken learning', 'Installed Piper voices turn lesson scripts and replies into WAV audio. Each learner has an independent playback queue. Prepared recordings on this page use the same local speech runtime.'],
    seat: ['Independent learner seats', 'Each learner has a microphone, Talk / Replay / Next controls and headphones. Language, placement, lesson position, practice and subject progress belong to that seat.'],
    esp: ['ESP32 audio and controls', 'One ESP32 captures two I2S microphone slots and routes two playback channels. The authenticated local Wi-Fi bridge sends bounded audio chunks and rejects stale sessions. Physical audio isolation still requires bench verification.'],
    hub: ['Local laptop', 'Generates and checks lessons, translates content, recognizes speech, and produces spoken responses. Models and educational files stay local. Internet is not required after setup.']
};
document.querySelectorAll('[data-node]').forEach(button => button.addEventListener('click', () => {
    document.querySelectorAll('[data-node]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    const [title, description] = architecture[button.dataset.node];
    document.getElementById('node-title').textContent = title;
    document.getElementById('node-description').textContent = description;
}));
const contexts = {
    temporary: 'A portable local setup can help an educator bring familiar-language instruction into a temporary classroom, once equipment and power are available.',
    community: 'Shared equipment can support independent lessons in a community classroom, with educator-reviewed content and a separate language choice for each seat.',
    mobile: 'Preloaded models and learning material can travel with an education program. Local power, safe equipment, and educator support are still required.'
};
document.querySelectorAll('[data-context]').forEach(button => button.addEventListener('click', () => {
    document.querySelectorAll('[data-context]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    document.getElementById('context-description').textContent = contexts[button.dataset.context];
    const point = document.querySelector('.map-points');
    if (point) point.style.opacity = button.dataset.context === 'temporary' ? '1' : '.55';
}));
const samples = {
    en: {text: 'Two equal halves make one whole.', question: 'What is one half plus one half?', correct: 'Yes. Two halves make one whole. Try a fresh problem in the learner app.', incorrect: 'Try again. Think about joining two equal halves.', hint: 'Imagine one whole divided into two equal pieces. Put both pieces together.'},
    es: {text: 'Dos mitades iguales forman un entero.', question: '¿Cuánto es un medio más un medio?', correct: 'Sí. Dos mitades forman un entero.', incorrect: 'Inténtalo de nuevo. Piensa en unir dos mitades iguales.', hint: 'Imagina un entero dividido en dos partes iguales. Junta las dos partes.'},
    ta: {text: 'இரண்டு சமமான பாதிகள் ஒரு முழுமையை உருவாக்குகின்றன.', question: 'அரை மற்றும் அரை சேர்ந்தால் எவ்வளவு?', correct: 'ஆம். இரண்டு பாதிகள் ஒரு முழுமையை உருவாக்குகின்றன.', incorrect: 'மீண்டும் முயற்சிக்கவும். இரண்டு சமமான பாதிகளைச் சேர்க்கவும்.', hint: 'ஒரு முழுமையை இரண்டு சம பாகங்களாகப் பிரித்து, இரண்டையும் சேர்க்கவும்.'},
    ar: {text: 'نصفان متساويان يشكلان واحدًا كاملًا.', question: 'ما ناتج نصف زائد نصف؟', correct: 'نعم. نصفان يشكلان واحدًا كاملًا.', incorrect: 'حاول مرة أخرى. فكر في جمع نصفين متساويين.', hint: 'تخيل شيئًا كاملًا مقسمًا إلى جزأين متساويين. اجمع الجزأين.'},
    uk: {text: 'Дві рівні половини утворюють одне ціле.', question: 'Скільки буде половина плюс половина?', correct: 'Так. Дві половини утворюють одне ціле.', incorrect: 'Спробуйте ще раз. Уявіть дві рівні половини разом.', hint: 'Уявіть ціле, поділене на дві рівні частини. З’єднайте обидві частини.'}
};
let preparedAudio = {};
function selectSample() {
    const select = document.getElementById('demo-language');
    if (!select) return;
    const locale = select.value, example = samples[locale];
    for (const [id, key] of [['sample-text', 'text'], ['sample-question', 'question']]) {
        const element = document.getElementById(id);
        element.textContent = preparedAudio[locale]?.text && key === 'text' ? preparedAudio[locale].text : example[key];
        element.lang = locale; element.dir = locale === 'ar' ? 'rtl' : 'auto';
    }
    document.getElementById('language-tag').textContent = locale.toUpperCase();
    const feedback = document.getElementById('sample-feedback');
    feedback.textContent = ''; feedback.lang = locale; feedback.dir = locale === 'ar' ? 'rtl' : 'auto';
    document.querySelectorAll('[data-answer]').forEach(button => button.classList.remove('selected'));
    const audio = document.getElementById('demo-audio'); audio.pause();
    if (preparedAudio[locale]?.audio) {
        audio.src = '/static/demo/' + locale + '.wav'; audio.hidden = false;
        document.getElementById('audio-status').textContent = 'Prepared offline Piper recording. Playback starts only when you press Play.';
    } else {
        audio.removeAttribute('src'); audio.hidden = true;
        document.getElementById('audio-status').textContent = 'Text preview. Prepared audio is unavailable for this language.';
    }
}
const languageSelect = document.getElementById('demo-language');
if (languageSelect) {
    languageSelect.addEventListener('change', selectSample);
    document.querySelectorAll('[data-answer]').forEach(button => button.addEventListener('click', () => {
        document.querySelectorAll('[data-answer]').forEach(item => item.classList.toggle('selected', item === button));
        document.getElementById('sample-feedback').textContent = samples[languageSelect.value][button.dataset.answer === '1' ? 'correct' : 'incorrect'];
    }));
    document.getElementById('demo-hint').addEventListener('click', () => {
        document.getElementById('sample-feedback').textContent = samples[languageSelect.value].hint;
    });
    selectSample();
    fetch('/static/demo/languages.json').then(response => {
        if (!response.ok) throw new Error('Prepared audio unavailable');
        return response.json();
    }).then(data => { preparedAudio = data; selectSample(); }).catch(() => {});
    document.getElementById('demo-audio').addEventListener('error', () => {
        document.getElementById('audio-status').textContent = 'Audio could not be loaded. The text example remains available.';
    });
}
if (document.body.classList.contains('app-page')) {
    const busy = document.createElement('div'); busy.className = 'app-busy'; busy.role = 'status'; busy.hidden = true;
    document.body.append(busy);
    window.setLumaBusy = message => { busy.textContent = message; busy.hidden = !message; };
    document.querySelectorAll('form').forEach(form => form.addEventListener('submit', event => {
        if (!form.checkValidity()) return;
        const action = event.submitter?.value || '';
        busy.textContent = /preview|publish/.test(action) ? 'Generating and checking your lesson locally. This may take a few minutes. Keep this tab open.' : 'Applying your action…';
        busy.hidden = false;
        form.setAttribute('aria-busy', 'true');
    }));
    addEventListener('pageshow', () => { busy.hidden = true; document.querySelectorAll('[aria-busy=true]').forEach(item => item.removeAttribute('aria-busy')); });
}
const sessionWatch = document.getElementById('session-watch');
if (sessionWatch) {
    const seat = new URLSearchParams(location.search).get('seat');
    const endpoint = '/session-status' + (seat === 'A' || seat === 'B' ? '?seat=' + seat : '');
    let polling = false;
    setInterval(async () => {
        if (polling || document.hidden) return;
        polling = true;
        try {
            const response = await fetch(endpoint, {cache: 'no-store'});
            if (!response.ok) throw new Error('Connection unavailable');
            const status = await response.json();
            const editing = document.activeElement?.matches('input,textarea,select') ||
                [...document.querySelectorAll('input[type=text], input:not([type]), textarea')].some(input => input.value.trim());
            const audioPlaying = [...document.querySelectorAll('audio')].some(audio => !audio.paused);
            if (status.version !== sessionWatch.dataset.version && !editing && !audioPlaying) location.reload();
            sessionWatch.hidden = true;
        } catch {
            sessionWatch.hidden = false; sessionWatch.role = 'status';
            sessionWatch.textContent = 'Connection to the local app was interrupted. Retrying automatically; your saved progress is retained.';
        } finally { polling = false; }
    }, 2000);
}
