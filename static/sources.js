/* Retain output choices across mode confirmation and preview navigation. */
function lessonSettings() {
    return {
        languages: [...document.querySelectorAll('input[name="languages"]:checked')].map(input => input.value),
        questions: document.getElementById('question-mode').value,
        length: document.getElementById('lesson-length').value
    };
}
function setupLessonSettings() {
    const settings = document.getElementById('lesson-generation-settings');
    if (!settings) return;
    const key = 'luma-lesson-settings-' + settings.dataset.audioMode;
    const inputs = [...document.querySelectorAll('input[name="languages"]')];
    try {
        const saved = JSON.parse(localStorage.getItem(key) || 'null');
        if (saved && Array.isArray(saved.languages)) {
            inputs.forEach(input => { input.checked = saved.languages.includes(input.value); });
            if (['light', 'standard', 'extended'].includes(saved.questions)) document.getElementById('question-mode').value = saved.questions;
            if (['source', 'brief', 'regular', 'detailed'].includes(saved.length)) document.getElementById('lesson-length').value = saved.length;
        }
    } catch { /* Explicit current selection remains visible if storage is unavailable. */ }
    const update = () => {
        const options = lessonSettings();
        const labels = inputs.filter(input => input.checked).map(input => input.parentElement.textContent.trim());
        document.getElementById('lesson-language-summary').textContent = labels.length
            ? 'Lesson text and audio will be prepared in: ' + labels.join(', ') + '.'
            : 'Select at least one output language before generating.';
        try { localStorage.setItem(key, JSON.stringify(options)); } catch { /* Server still validates submitted choices. */ }
    };
    settings.addEventListener('change', update);
    document.getElementById('lesson-generation-form').addEventListener('submit', event => {
        update();
        if (!lessonSettings().languages.length) { event.preventDefault(); }
    });
    update();
}

/* Source documents remain data: all extracted text is inserted through textContent/value. */
const sourceStatus = (text, error = false) => {
    const element = document.getElementById('source-status');
    element.textContent = text; element.classList.toggle('error-state', error);
};
async function sourceRequest(path, data) {
    const response = await fetch(path, data === undefined ? {} : {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
    });
    const raw = await response.text();
    let value;
    try { value = JSON.parse(raw); } catch { throw new Error('Source request failed. Reload the page and retry.'); }
    if (!response.ok) throw new Error(value.error || 'Source request failed.');
    return value;
}
async function sourcePoll(id) {
    for (;;) {
        const job = await sourceRequest('/sources/job/' + id);
        sourceStatus(job.stage + ' (' + job.done + '/' + job.total + ')');
        const progress = document.getElementById('source-progress');
        if (job.done) progress.value = job.done * 100 / job.total;
        else progress.removeAttribute('value');
        if (job.status === 'failed') throw new Error(job.error);
        if (job.status === 'complete') {
            progress.value = 100;
            sourceStatus('Completed in ' + job.elapsed_seconds.toFixed(1) + ' seconds.');
            return job.result;
        }
        await new Promise(resolve => setTimeout(resolve, 800));
    }
}
async function sourceFiles() {
    try {
        const files = [...document.getElementById('source-files').files];
        if (!files.length) throw new Error('Choose at least one document to upload.');
        if (files.length > 20) throw new Error('Upload up to 20 documents at a time.');
        for (const file of files) {
            const job = await new Promise((resolve, reject) => {
                const xhr = new XMLHttpRequest();
                xhr.open('POST', '/sources/upload');
                xhr.setRequestHeader('X-Luma-Filename', encodeURIComponent(file.name));
                xhr.setRequestHeader('X-Luma-Language', document.getElementById('source-language').value);
                xhr.upload.onprogress = event => {
                    sourceStatus('Uploading ' + file.name);
                    if (event.lengthComputable) document.getElementById('source-progress').value = event.loaded * 100 / event.total;
                };
                xhr.onload = () => {
                    try {
                        const value = JSON.parse(xhr.responseText);
                        if (xhr.status !== 202) throw new Error(value.error || 'Upload rejected.');
                        resolve(value);
                    } catch (error) { reject(error); }
                };
                xhr.onerror = () => reject(new Error('Upload connection failed.'));
                xhr.send(file);
            });
            await sourcePoll(job.id);
            await sourceRefresh();
        }
    } catch (error) { sourceStatus(error.message, true); }
}
async function sourcePaste() {
    try {
        await sourceRequest('/sources/paste', {text: document.getElementById('source').value,
            locale: document.getElementById('source-language').value});
        await sourceRefresh(); sourceStatus('Pasted source saved.');
    } catch (error) { sourceStatus(error.message, true); }
}
async function sourceRefresh() {
    const records = await sourceRequest('/sources');
    const list = document.getElementById('source-list'); list.replaceChildren();
    if (!records.length) {
        const empty = document.createElement('p'); empty.className = 'empty-state';
        empty.textContent = 'Your source library is empty. Upload documents or save pasted text to begin.';
        list.append(empty);
    }
    for (const record of records) {
        const section = document.createElement('section'); section.className = 'source-item';
        const label = document.createElement('label');
        const check = document.createElement('input'); check.type = 'checkbox'; check.value = record.id;
        check.className = 'source-select'; check.checked = Boolean(record.text.trim());
        label.append(check, document.createTextNode(record.name + ' · ' + record.locale));
        const ocrBlocks = record.blocks.filter(block => block.method === 'ocr' && block.text.trim());
        const measured = ocrBlocks.filter(block => Number.isFinite(block.confidence));
        const confidence = document.createElement('p');
        if (ocrBlocks.length) {
            if (measured.length === ocrBlocks.length) {
                const weight = measured.reduce((sum, block) => sum + block.text.length, 0);
                const score = measured.reduce((sum, block) => sum + block.confidence * block.text.length, 0) / weight;
                confidence.textContent = 'OCR confidence: ' + Math.round(score * 100) + '% · recognition estimate';
            } else {
                confidence.textContent = 'OCR confidence unavailable for this saved extraction. Highlighted text needs review.';
            }
        } else confidence.hidden = true;
        const otherWarnings = record.warnings.filter(warning => !warning.includes('Low OCR confidence'));
        const warning = document.createElement('p'); warning.className = 'source-warning';
        warning.textContent = otherWarnings.join(' '); warning.hidden = !otherWarnings.length;
        const details = document.createElement('details');
        const summary = document.createElement('summary'); summary.textContent = 'View / edit extracted text';
        const text = document.createElement('textarea'); text.value = record.text; text.dir = 'auto'; text.rows = 10; text.setAttribute('aria-label', 'Extracted text for ' + record.name);
        const save = document.createElement('button'); save.type = 'button'; save.textContent = 'Save edits';
        save.onclick = async () => {
            try { await sourceRequest('/sources/edit', {id: record.id, text: text.value, locale: record.locale});
                sourceStatus('Edits saved.'); await sourceRefresh(); } catch (error) { sourceStatus(error.message, true); }
        };
        const references = document.createElement('p');
        references.textContent = record.blocks.map(block => block.reference + ' (' + block.method + ')').join('; ');
        const referenceDetails = document.createElement('details');
        const referenceSummary = document.createElement('summary'); referenceSummary.textContent = 'Source references';
        referenceDetails.append(referenceSummary, references);
        const flagged = record.blocks.filter(block => block.text &&
            (block.warning?.includes('Low OCR confidence') || (Number.isFinite(block.confidence) && block.confidence < .85)));
        if (flagged.length && !record.edited) {
            const review = document.createElement('details');
            const heading = document.createElement('summary'); heading.textContent = 'Highlighted text to review';
            review.append(heading);
            for (const block of flagged) {
                const line = document.createElement('p');
                const mark = document.createElement('mark'); mark.textContent = block.text;
                line.append(document.createTextNode(block.reference + ': '), mark); review.append(line);
            }
            details.append(summary, review, text, save, referenceDetails);
        } else details.append(summary, text, save, referenceDetails);
        const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Remove source';
        remove.onclick = async () => {
            try { await sourceRequest('/sources/delete', {id: record.id}); await sourceRefresh(); }
            catch (error) { sourceStatus(error.message, true); }
        };
        section.append(label, confidence, warning, details, remove); list.append(section);
    }
    const sequences = await sourceRequest('/sources/curricula');
    const container = document.getElementById('source-results'); container.replaceChildren();
    for (const sequence of sequences.slice(0, 1)) {
        const title = document.createElement('p');
        title.textContent = 'Saved sequence: ' + sequence.done + '/' + sequence.total + ' lessons processed';
        container.append(title);
        sourceRender(sequence.results, container);
    }
}
async function sourceGenerate() {
    try {
        const ids = [...document.querySelectorAll('.source-select:checked')].map(input => input.value);
        const settings = lessonSettings();
        if (!settings.languages.length) throw new Error('Select at least one lesson language.');
        if (!ids.length) throw new Error('Select at least one source.');
        document.getElementById('source-results').replaceChildren();
        const job = await sourceRequest('/sources/generate', {ids, ...settings});
        const results = await sourcePoll(job.id);
        const container = document.getElementById('source-results'); container.replaceChildren();
        sourceRender(results, container);
    } catch (error) { sourceStatus(error.message, true); }
}
setupLessonSettings();
sourceRefresh().catch(error => sourceStatus(error.message, true));

function sourceRender(results, container) {
    for (const result of results) {
        const item = document.createElement('section'); item.className = 'source-result';
        const title = document.createElement('h3');
        title.textContent = (result.topics || []).join(' · ') || result.name;
        const status = document.createElement('p'); status.className = 'source-result-status';
        status.textContent = 'Part ' + result.sequence + ' · ' + result.name + ' · ' +
            (result.status === 'preview' ? 'Ready to review' : result.status === 'invalid' ? 'Needs attention' : result.status);
        item.append(title, status);
        if (result.error) {
            const error = document.createElement('p'); error.className = 'source-warning';
            error.textContent = result.error; item.append(error);
        }
        if (result.status === 'preview') {
            const link = document.createElement('a'); link.href = '/sources/review/' + result.review_id;
            link.className = 'source-action'; link.textContent = 'Review lesson & audio'; item.append(link);
        } else if (result.status === 'invalid') {
            const edit = document.createElement('button'); edit.type = 'button'; edit.textContent = 'Review source text';
            edit.onclick = () => {
                const input = [...document.querySelectorAll('.source-select')].find(input => input.value === result.source_id);
                if (input) {
                    const section = input.closest('section'); section.querySelector('details').open = true;
                    section.scrollIntoView({behavior: 'smooth', block: 'center'});
                    section.querySelector('textarea').focus({preventScroll: true});
                }
            };
            item.append(edit);
        }
        container.append(item);
    }
}

let sourceOperationRunning = false;
function sourceOperation(action) {
    return async function (...args) {
        if (sourceOperationRunning) return;
        sourceOperationRunning = true;
        const controls = [...document.querySelectorAll('button[onclick^="source"], #source-list button')];
        controls.forEach(button => { button.disabled = true; });
        sourceStatus('Starting local source operation…');
        document.getElementById('source-progress').removeAttribute('value');
        try { return await action(...args); }
        finally {
            sourceOperationRunning = false;
            document.querySelectorAll('button[onclick^="source"], #source-list button').forEach(button => { button.disabled = false; });
            document.getElementById('source-progress').value = document.getElementById('source-status').classList.contains('error-state') ? 0 : 100;
        }
    };
}
sourceFiles = sourceOperation(sourceFiles);
sourcePaste = sourceOperation(sourcePaste);
sourceGenerate = sourceOperation(sourceGenerate);
