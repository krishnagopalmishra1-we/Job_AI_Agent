// Navigation Logic
document.querySelectorAll('.nav-btn').forEach(btn => {
    btn.addEventListener('click', (e) => {
        const el = e.currentTarget;  // robust even when an inner <span> is clicked
        if (['discoverBtn', 'discoverNowBtn', 'refreshMetaBtn'].includes(el.id)) return;
        if (!el.dataset.target) return;

        document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
        document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));

        el.classList.add('active');
        document.getElementById(el.dataset.target).classList.add('active');

        if (el.dataset.target === 'manual') loadManualQueue();
        if (el.dataset.target === 'applied') loadApplied();
        if (el.dataset.target === 'dashboard') { loadConfig(); loadStats(); }
    });
});

let currentJobId = null;
let currentJobLink = null;
let currentApplyType = 'easy_apply';
let currentRedirectUrl = null;
let currentUnansweredQuestions = [];

// Fetch Data
async function loadJobs() {
    try {
        const res = await fetch('/api/pending');
        const data = await res.json();
        renderJobs(data.data || []);
    } catch (err) {
        console.error(err);
        document.getElementById('job-list').innerHTML = `<div class="loading">Failed to load jobs</div>`;
    }
}

async function loadConfig() {
    const res = await fetch('/api/config');
    const data = await res.json();
    document.getElementById('conf-keywords').innerText = data.keywords;
    document.getElementById('conf-location').innerText = data.location;
    document.getElementById('conf-headless').innerText = data.headless ? 'Enabled (Hidden)' : 'Disabled (Visible)';
}

async function loadStats() {
    try {
        const res = await fetch('/api/stats');
        const data = await res.json();
        document.getElementById('stat-scraped').innerText = data.scraped_today;
        document.getElementById('stat-filtered').innerText = data.filtered_today;
        document.getElementById('stat-inbox').innerText = data.inbox_count;
        document.getElementById('stat-applied').innerText = data.applied_today;
        const manualEl = document.getElementById('stat-manual');
        if (manualEl) manualEl.innerText = data.manual_count || 0;
        const successEl = document.getElementById('stat-success');
        if (successEl) successEl.innerText = `${(data.success_rate || 0).toFixed ? data.success_rate.toFixed(1) : data.success_rate}%`;
        updateManualBadge(data.manual_count || 0);
    } catch (err) {
        console.error('Stats Error:', err);
    }
}

// Applied jobs + outcome recording (audit #3) ────────────────────────────────
const OUTCOME_OPTIONS = ['pending', 'interview', 'offer', 'rejected', 'no_response'];

async function loadApplied() {
    try {
        const res = await fetch('/api/applied');
        const data = await res.json();
        renderApplied(data.data || []);
    } catch (err) {
        console.error(err);
        document.getElementById('applied-list').innerHTML =
            `<div class="loading">Failed to load applied jobs</div>`;
    }
}

function renderApplied(jobs) {
    const container = document.getElementById('applied-list');
    if (!jobs.length) {
        container.innerHTML = `<div class="loading">No applied jobs yet.</div>`;
        return;
    }
    container.innerHTML = '';
    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'job-card manual-card';
        const opts = OUTCOME_OPTIONS.map(o =>
            `<option value="${o}" ${o === (job.outcome || 'pending') ? 'selected' : ''}>${o}</option>`).join('');
        const loc = job.location ? ` · ${job.location}` : '';
        card.innerHTML = `
            <h3>${job.title}</h3>
            <div class="company">${job.company}${loc}</div>
            <div class="score">${(job.match_score || 0).toFixed(1)}% Match</div>
            <div class="manual-actions">
                <label style="font-size:13px;color:var(--text-dim);align-self:center;">Outcome:</label>
                <select class="outcome-select btn neutral" data-id="${job.id}">${opts}</select>
            </div>
        `;
        container.appendChild(card);
    });
    container.querySelectorAll('.outcome-select').forEach(sel => {
        sel.addEventListener('change', async (e) => {
            const id = e.currentTarget.dataset.id;
            try {
                await fetch(`/api/outcome/${id}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ outcome: e.currentTarget.value })
                });
                loadStats();
            } catch (err) { console.error(err); }
        });
    });
}

function updateManualBadge(n) {
    const badge = document.getElementById('manual-badge');
    if (!badge) return;
    badge.innerText = n;
    badge.style.display = n ? 'inline-block' : 'none';
}

// Manual Application Queue (Bug 3) ───────────────────────────────────────────
async function loadManualQueue() {
    try {
        const res = await fetch('/api/manual_queue');
        const data = await res.json();
        renderManualQueue(data.data || []);
    } catch (err) {
        console.error(err);
        document.getElementById('manual-list').innerHTML =
            `<div class="loading">Failed to load manual queue</div>`;
    }
}

function renderManualQueue(jobs) {
    const container = document.getElementById('manual-list');
    updateManualBadge(jobs.length);
    if (!jobs.length) {
        container.innerHTML = `<div class="loading">No jobs require manual application right now.</div>`;
        return;
    }
    container.innerHTML = '';
    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'job-card manual-card';
        const applyUrl = job.application_url || job.link;
        const savedPath = job.tailored_resume_path
            ? `<div class="manual-path" title="${job.tailored_resume_path}">Tailored resume: ${job.tailored_resume_path}</div>`
            : '';
        card.innerHTML = `
            <h3>${job.title}</h3>
            <div class="company">${job.company}</div>
            <div class="score">${(job.match_score || 0).toFixed(1)}% Match</div>
            <div class="manual-actions">
                <a class="btn primary" href="${applyUrl}" target="_blank" rel="noopener">Open Company Portal ↗</a>
                <a class="btn neutral" href="/api/jobs/${job.id}/resume/pdf" target="_blank">Resume PDF</a>
                <a class="btn neutral" href="/api/jobs/${job.id}/resume/docx" target="_blank">Resume DOCX</a>
                <button class="btn cancel mark-applied" data-id="${job.id}">Mark Applied</button>
            </div>
            ${savedPath}
        `;
        container.appendChild(card);
    });
    container.querySelectorAll('.mark-applied').forEach(b => {
        b.addEventListener('click', async (e) => {
            const id = e.currentTarget.dataset.id;
            e.currentTarget.innerText = 'Saving...';
            try {
                await fetch(`/api/external_apply/${id}`, { method: 'POST' });
                loadManualQueue();
                loadStats();
            } catch (err) {
                console.error(err);
                e.currentTarget.innerText = 'Mark Applied';
            }
        });
    });
}

// Session expiry alert banner (Bug 1) ────────────────────────────────────────
async function pollSessionStatus() {
    const banner = document.getElementById('session-alert');
    if (!banner) return;
    try {
        const res = await fetch('/api/session_status');
        const data = await res.json();
        const expired = data.expired || [];
        if (expired.length) {
            const msgs = expired.map(p => {
                const info = (data.data && data.data[p]) || {};
                return info.detail || `${p} session expired — run python login_setup.py --platform ${p} to refresh`;
            });
            banner.innerHTML = msgs.map(m => `⚠️ ${m}`).join('<br>');
            banner.style.display = 'block';
        } else {
            banner.style.display = 'none';
        }
    } catch (_) {
        // leave banner as-is on transient errors
    }
}

function renderJobs(jobs) {
    const container = document.getElementById('job-list');
    if (jobs.length === 0) {
        container.innerHTML = `<div class="loading">No jobs waiting for approval. Click "Scan & Discover".</div>`;
        return;
    }

    container.innerHTML = '';
    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'job-card';

        const applyType = job.apply_type || (job.is_easy_apply ? 'easy_apply' : 'company_portal');
        const badgeColor = applyType === 'company_portal' ? '#6366f1' : '#10b981';
        const badgeText = job.apply_tag || (applyType === 'direct_apply' ? '? Direct Apply' : (applyType === 'easy_apply' ? '? Easy Apply' : '?? Company Portal Apply'));
        const postedTime = job.posted_time || 'Unknown';

        card.innerHTML = `
            <h3>${job.title}</h3>
            <div class="company">${job.company}${job.location ? ' · ' + job.location : ''}</div>
            <div style="font-size: 0.75rem; margin: 8px 0; display: flex; align-items: center; gap: 8px;">
                <span style="background: ${badgeColor}; color: white; padding: 3px 6px; border-radius: 4px; font-weight: 500;">
                    ${badgeText}
                </span>
                <span style="color: #9ca3af; font-weight: 500;">Posted: ${postedTime}</span>
            </div>
            <div class="score">${job.match_score.toFixed(1)}% Match</div>
        `;
        card.addEventListener('click', () => openModal(job));
        container.appendChild(card);
    });
}

// Modal Logic
function openModal(job) {
    currentJobId = job.id;
    currentJobLink = job.link;
    currentApplyType = job.apply_type || (job.is_easy_apply ? 'easy_apply' : 'company_portal');
    currentRedirectUrl = job.redirect_url || null;

    document.getElementById('modal-title').innerText = job.title;
    document.getElementById('modal-company').innerText = job.company;
    document.getElementById('modal-score').innerText = job.match_score.toFixed(1);
    document.getElementById('modal-rationale').innerText = job.rationale;
    document.getElementById('modal-reqs').innerText = job.requirements;
    // Pre-fill with AI-generated per-job cover message if available
    const aiMessage = job.recruiter_message && job.recruiter_message.trim()
        ? job.recruiter_message.trim()
        : 'Hi Recruiting Team,\n\nI am very interested in this role and believe my experiences strongly align with your requirements.\n\nBest,\nKrishna';
    document.getElementById('modal-message').value = aiMessage;
    document.getElementById('modal-resume').innerText = job.tailored_resume;
    const downloadsWrap = document.getElementById('portal-resume-downloads');
    const pdfLink = document.getElementById('downloadResumePdf');
    const docxLink = document.getElementById('downloadResumeDocx');
    pdfLink.href = `/api/jobs/${job.id}/resume/pdf`;
    docxLink.href = `/api/jobs/${job.id}/resume/docx`;

    const approveBtn = document.getElementById('approveBtn');
    hideAnswerFormPanel();
    if (currentApplyType === 'company_portal') {
        approveBtn.innerText = 'Open Portal & Mark Applied';
        approveBtn.style.backgroundColor = '#6366f1';
        downloadsWrap.style.display = 'block';
    } else if (currentApplyType === 'direct_apply') {
        approveBtn.innerText = 'Approve & Direct Apply';
        approveBtn.style.backgroundColor = '';
        downloadsWrap.style.display = 'none';
    } else {
        approveBtn.innerText = 'Approve & Execute';
        approveBtn.style.backgroundColor = '';
        downloadsWrap.style.display = 'none';
    }

    document.getElementById('reviewModal').classList.add('active');
}

function closeModal() {
    document.getElementById('reviewModal').classList.remove('active');
    document.getElementById('portal-resume-downloads').style.display = 'none';
    hideAnswerFormPanel();
    currentJobId = null;
    currentJobLink = null;
    currentRedirectUrl = null;
}

function showAnswerFormPanel(questions) {
    currentUnansweredQuestions = Array.isArray(questions) ? [...new Set(questions)] : [];
    const panel = document.getElementById('answerFormPanel');
    const fields = document.getElementById('answerFormFields');
    fields.innerHTML = '';

    currentUnansweredQuestions.forEach((question, idx) => {
        const wrap = document.createElement('div');
        wrap.innerHTML = `
            <label style="display:block; font-size:0.9rem; margin-bottom:6px; color:#d1d5db;">${question}</label>
            <input id="answer-field-${idx}" data-question="${encodeURIComponent(question)}" style="width:100%; padding:10px 12px; border-radius:8px; border:1px solid rgba(255,255,255,0.15); background:#111827; color:#fff;" />
        `;
        fields.appendChild(wrap);
    });

    panel.style.display = currentUnansweredQuestions.length ? 'block' : 'none';
}

function hideAnswerFormPanel() {
    currentUnansweredQuestions = [];
    document.getElementById('answerFormPanel').style.display = 'none';
    document.getElementById('answerFormFields').innerHTML = '';
}

async function executeCurrentJob() {
    const res = await fetch(`/api/execute/${currentJobId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: document.getElementById('modal-message').value })
    });
    return res.json();
}

document.getElementById('closeModalBtn').addEventListener('click', closeModal);

// Actions
document.getElementById('discoverBtn').addEventListener('click', async (e) => {
    if (e.target.innerText === 'Scanning...') return;
    e.target.innerText = 'Scanning...';

    try {
        await fetch('/api/discover', { method: 'POST' });

        let attempts = 0;
        const pollInterval = setInterval(async () => {
            attempts++;
            await loadJobs();
            await loadStats();

            if (attempts >= 24) {
                clearInterval(pollInterval);
                e.target.innerText = 'Scan & Discover';
            }
        }, 10000);
    } catch (err) {
        console.error(err);
        e.target.innerText = 'Scan & Discover';
    }
});

document.getElementById('discoverNowBtn').addEventListener('click', async (e) => {
    if (e.target.innerText === 'Rescanning...') return;
    e.target.innerText = 'Rescanning...';
    try {
        const res = await fetch('/api/discover_now', { method: 'POST' });
        const data = await res.json();
        alert(data.message || 'Rescan finished.');
        await loadJobs();
        await loadStats();
    } catch (err) {
        console.error(err);
        alert('Rescan failed. Check backend logs.');
    } finally {
        e.target.innerText = 'Rescan Now (.env)';
    }
});

document.getElementById('refreshMetaBtn').addEventListener('click', async (e) => {
    if (e.target.innerText === 'Refreshing...') return;
    e.target.innerText = 'Refreshing...';
    try {
        const res = await fetch('/api/refresh_inbox_metadata', { method: 'POST' });
        const data = await res.json();
        const report = (data && data.data) || {};
        alert(`Refreshed metadata. Checked: ${report.checked || 0}, Updated: ${report.updated || 0}`);
        await loadJobs();
        await loadStats();
    } catch (err) {
        console.error(err);
        alert('Metadata refresh failed. Check backend logs.');
    } finally {
        e.target.innerText = 'Refresh Inbox Dates';
    }
});

document.getElementById('approveBtn').addEventListener('click', async (e) => {
    const btn = e.target;

    if (currentApplyType === 'company_portal') {
        window.open(currentRedirectUrl || currentJobLink, '_blank');
        try {
            await fetch(`/api/external_apply/${currentJobId}`, { method: 'POST' });
        } catch (err) {
            console.error(err);
        }
        closeModal();
        loadJobs();
        loadStats();
        return;
    }

    btn.innerText = 'Executing...';

    try {
        const data = await executeCurrentJob();
        const details = data.details || {};
        const dStatus = details.status;

        // External company portal → Manual Queue. Do NOT mark applied here; the
        // user applies on the portal then clicks "Mark Applied" in that queue.
        if (dStatus === 'requires_manual' || dStatus === 'portal_redirect') {
            const url = details.application_url || details.redirect_url;
            if (url) window.open(url, '_blank');
            alert('This role applies on an external company portal. It has been moved to your Manual Queue with the tailored resume attached.');
            closeModal();
            loadJobs(); loadManualQueue(); loadStats();
            return;
        }

        // Additional questions block submission → capture answers and retry.
        if (dStatus === 'needs_answers' && Array.isArray(details.unanswered_questions) && details.unanswered_questions.length > 0) {
            alert('Agent Notice: ' + data.message);
            showAnswerFormPanel(details.unanswered_questions);
            return;
        }

        // Login session expired → surface the actionable alert; job stays in inbox.
        if (dStatus === 'session_expired') {
            alert('Login session expired: ' + (details.message || data.message));
            pollSessionStatus();
            closeModal();
            loadJobs(); loadStats();
            return;
        }

        if (data.status !== 'success') {
            alert('Application not completed: ' + (data.message || 'failed'));
            closeModal();
        } else {
            alert(data.message || 'Application submitted.');
            closeModal();
        }

        loadJobs();
        loadStats();
    } catch (err) {
        console.error(err);
    } finally {
        if (currentApplyType === 'direct_apply') {
            btn.innerText = 'Approve & Direct Apply';
        } else {
            btn.innerText = 'Approve & Execute';
        }
    }
});

document.getElementById('saveAnswersBtn').addEventListener('click', async () => {
    const answers = {};
    currentUnansweredQuestions.forEach((question, idx) => {
        const el = document.getElementById(`answer-field-${idx}`);
        const value = el && el.value ? el.value.trim() : '';
        if (value) {
            answers[question] = value;
        }
    });

    if (Object.keys(answers).length === 0) {
        alert('Enter at least one answer before retrying.');
        return;
    }

    try {
        await fetch('/api/form_answers', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ answers })
        });

        hideAnswerFormPanel();
        const data = await executeCurrentJob();
        if (data.status === 'success') {
            alert(data.message || 'Application submitted.');
            closeModal();
            loadJobs();
            loadStats();
            return;
        }

        const details = data.details || {};
        if (details.status === 'needs_answers' && Array.isArray(details.unanswered_questions) && details.unanswered_questions.length > 0) {
            showAnswerFormPanel(details.unanswered_questions);
            alert('More answers are needed. The agent saved your first set and retried.');
            return;
        }

        alert(data.message || 'Retry completed.');
        closeModal();
        loadJobs();
        loadStats();
    } catch (err) {
        console.error(err);
        alert('Failed to save answers or retry application.');
    }
});

document.getElementById('cancelAnswersBtn').addEventListener('click', hideAnswerFormPanel);

document.getElementById('rejectBtn').addEventListener('click', async (e) => {
    e.target.innerText = 'Rejecting...';
    try {
        await fetch(`/api/reject/${currentJobId}`, { method: 'POST' });
        closeModal();
        loadJobs();
        loadStats();
    } catch (err) {
        console.error(err);
    } finally {
        e.target.innerText = 'Reject Application';
    }
});

// Boot
loadJobs();
loadConfig();
loadStats();
pollSessionStatus();
setInterval(pollSessionStatus, 12000);

// ── Real-time agent status polling ──────────────────────────────────────────
const _statusDot  = document.getElementById('agent-status-dot');
const _statusText = document.getElementById('agent-status-text');

async function pollAgentStatus() {
    try {
        const res  = await fetch('/api/status');
        const data = await res.json();
        const s    = data.data || {};
        const phase = s.phase || 'idle';
        _statusText.innerText = s.message || 'Ready';
        _statusDot.style.background =
            phase === 'discovering' ? '#f59e0b' :
            phase === 'applying'    ? '#10b981' :
                                      '#6ee7b7';
    } catch (_) {
        _statusText.innerText = 'Backend unreachable';
        _statusDot.style.background = '#ef4444';
    }
}

pollAgentStatus();
setInterval(pollAgentStatus, 4000);
