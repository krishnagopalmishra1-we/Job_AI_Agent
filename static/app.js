// ── Helpers ──────────────────────────────────────────────────────────────

function sourceBadgeHtml(source) {
    const s = (source || '').toLowerCase();
    if (s === 'linkedin') return `<span class="source-badge linkedin"><i class="fa-brands fa-linkedin-in"></i> LinkedIn</span>`;
    if (s === 'naukri')   return `<span class="source-badge naukri"><i class="fa-solid fa-briefcase"></i> Naukri</span>`;
    return `<span class="source-badge unknown"><i class="fa-solid fa-globe"></i> ${source || 'Unknown'}</span>`;
}

function scoreChipHtml(score) {
    const v   = parseFloat(score) || 0;
    const cls = v >= 70 ? 'high' : v >= 50 ? 'med' : 'low';
    return `<span class="score-chip ${cls}"><i class="fa-solid fa-star"></i> ${v.toFixed(1)}% Match</span>`;
}

function applyChipHtml(applyType, applyTag) {
    const map = {
        easy_apply:     { cls: 'easy',   icon: 'fa-bolt',        label: 'Easy Apply' },
        direct_apply:   { cls: 'direct', icon: 'fa-paper-plane', label: 'Direct Apply' },
        company_portal: { cls: 'portal', icon: 'fa-building',    label: 'Company Portal' },
    };
    const t    = map[applyType] || map.company_portal;
    const text = applyTag || t.label;
    return `<span class="apply-chip ${t.cls}"><i class="fa-solid ${t.icon}"></i> ${text}</span>`;
}

function timeChipHtml(postedTime) {
    if (!postedTime || postedTime === 'Unknown') return '';
    return `<span class="time-chip"><i class="fa-regular fa-clock"></i> ${postedTime}</span>`;
}

// ── Navigation ────────────────────────────────────────────────────────────

function navigateTo(target) {
    document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));

    const btn  = document.querySelector(`.nav-btn[data-target="${target}"]`);
    const page = document.getElementById(target);
    if (btn)  btn.classList.add('active');
    if (page) page.classList.add('active');

    if (target === 'manual')    loadManualQueue();
    if (target === 'applied')   loadApplied();
    if (target === 'dashboard') { loadConfig(); loadStats(); }
}

document.querySelectorAll('.nav-btn').forEach(btn => {
    btn.addEventListener('click', (e) => {
        const el = e.currentTarget;
        if (['discoverBtn', 'discoverNowBtn', 'refreshMetaBtn'].includes(el.id)) return;
        if (!el.dataset.target) return;
        navigateTo(el.dataset.target);
    });
});

// Metric cards: click → navigate to relevant page
document.querySelectorAll('.metric-card.clickable').forEach(card => {
    card.addEventListener('click', () => {
        const target = card.dataset.navigate;
        if (target && target !== 'none') navigateTo(target);
    });
});

// ── State ─────────────────────────────────────────────────────────────────

let currentJobId   = null;
let currentJobLink = null;
let currentApplyType = 'easy_apply';
let currentRedirectUrl = null;
let currentUnansweredQuestions = [];

// ── Data loaders ──────────────────────────────────────────────────────────

async function loadJobs() {
    try {
        const res  = await fetch('/api/pending');
        const data = await res.json();
        renderJobs(data.data || []);
    } catch (err) {
        console.error(err);
        document.getElementById('job-list').innerHTML =
            `<div class="empty-state"><i class="fa-solid fa-triangle-exclamation"></i><span>Failed to load jobs</span></div>`;
    }
}

async function loadConfig() {
    const res  = await fetch('/api/config');
    const data = await res.json();
    document.getElementById('conf-keywords').textContent = data.keywords || '---';
    document.getElementById('conf-location').textContent = data.location || '---';
    document.getElementById('conf-headless').textContent = data.headless ? 'Enabled (Hidden)' : 'Disabled (Visible)';
}

async function loadStats() {
    try {
        const res  = await fetch('/api/stats');
        const data = await res.json();
        document.getElementById('stat-scraped').textContent  = data.scraped_today;
        document.getElementById('stat-filtered').textContent = data.filtered_today;
        document.getElementById('stat-inbox').textContent    = data.inbox_count;
        document.getElementById('stat-applied').textContent  = data.applied_today;
        const manualEl  = document.getElementById('stat-manual');
        if (manualEl) manualEl.textContent = data.manual_count || 0;
        const successEl = document.getElementById('stat-success');
        if (successEl) successEl.textContent = `${(data.success_rate || 0).toFixed ? data.success_rate.toFixed(1) : data.success_rate}%`;
        updateManualBadge(data.manual_count || 0);
    } catch (err) {
        console.error('Stats Error:', err);
    }
}

// ── Render: Inbox ─────────────────────────────────────────────────────────

function renderJobs(jobs) {
    const container = document.getElementById('job-list');
    if (!jobs.length) {
        container.innerHTML = `<div class="empty-state"><i class="fa-solid fa-inbox"></i><span>No jobs waiting for approval.<br>Click "Scan &amp; Discover" to find new roles.</span></div>`;
        return;
    }

    container.innerHTML = '';
    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'job-card';

        const applyType = job.apply_type || (job.is_easy_apply ? 'easy_apply' : 'company_portal');
        const loc = job.location
            ? `<span class="card-location"><i class="fa-solid fa-location-dot"></i>${job.location}</span>`
            : '';

        card.innerHTML = `
            <div class="card-top">
                <h3>${job.title}</h3>
                ${sourceBadgeHtml(job.source)}
            </div>
            <div class="card-company">
                <i class="fa-regular fa-building"></i>
                <span>${job.company}</span>
                ${loc}
            </div>
            <div class="card-chips">
                ${scoreChipHtml(job.match_score)}
                ${applyChipHtml(applyType, job.apply_tag)}
                ${timeChipHtml(job.posted_time)}
            </div>
        `;
        card.addEventListener('click', () => openModal(job));
        container.appendChild(card);
    });
}

// ── Render: Applied & Outcomes ────────────────────────────────────────────

const OUTCOME_OPTIONS = ['pending', 'interview', 'offer', 'rejected', 'no_response'];

async function loadApplied() {
    try {
        const res  = await fetch('/api/applied');
        const data = await res.json();
        renderApplied(data.data || []);
    } catch (err) {
        console.error(err);
        document.getElementById('applied-list').innerHTML =
            `<div class="empty-state"><i class="fa-solid fa-triangle-exclamation"></i><span>Failed to load applied jobs</span></div>`;
    }
}

function renderApplied(jobs) {
    const container = document.getElementById('applied-list');
    if (!jobs.length) {
        container.innerHTML = `<div class="empty-state"><i class="fa-solid fa-circle-check"></i><span>No applied jobs yet.</span></div>`;
        return;
    }
    container.innerHTML = '';
    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'job-card manual-card';

        const opts = OUTCOME_OPTIONS.map(o =>
            `<option value="${o}" ${o === (job.outcome || 'pending') ? 'selected' : ''}>${o}</option>`
        ).join('');

        const viewBtn = job.link
            ? `<a class="btn btn-neutral" href="${job.link}" target="_blank" rel="noopener"><i class="fa-solid fa-arrow-up-right-from-square"></i> View Job</a>`
            : '';

        const appliedDate = job.applied_at
            ? `<span class="time-chip" style="margin-top:4px;"><i class="fa-regular fa-calendar"></i> Applied ${new Date(job.applied_at).toLocaleDateString()}</span>`
            : '';

        card.innerHTML = `
            <div class="card-top">
                <h3>${job.title}</h3>
                ${sourceBadgeHtml(job.source)}
            </div>
            <div class="card-company">
                <i class="fa-regular fa-building"></i>
                <span>${job.company}</span>
                ${job.location ? `<span class="card-location"><i class="fa-solid fa-location-dot"></i>${job.location}</span>` : ''}
            </div>
            <div class="card-chips">
                ${scoreChipHtml(job.match_score)}
                ${appliedDate}
            </div>
            <div class="manual-actions">
                <label style="font-size:12px;color:var(--text-dim);align-self:center;">Outcome:</label>
                <select class="outcome-select" data-id="${job.id}">${opts}</select>
                ${viewBtn}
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
                    body: JSON.stringify({ outcome: e.currentTarget.value }),
                });
                loadStats();
            } catch (err) { console.error(err); }
        });
    });
}

// ── Render: Manual Queue ──────────────────────────────────────────────────

function updateManualBadge(n) {
    const badge = document.getElementById('manual-badge');
    if (!badge) return;
    badge.textContent   = n;
    badge.style.display = n ? 'inline-block' : 'none';
}

async function loadManualQueue() {
    try {
        const res  = await fetch('/api/manual_queue');
        const data = await res.json();
        renderManualQueue(data.data || []);
    } catch (err) {
        console.error(err);
        document.getElementById('manual-list').innerHTML =
            `<div class="empty-state"><i class="fa-solid fa-triangle-exclamation"></i><span>Failed to load manual queue</span></div>`;
    }
}

function renderManualQueue(jobs) {
    const container = document.getElementById('manual-list');
    updateManualBadge(jobs.length);
    if (!jobs.length) {
        container.innerHTML = `<div class="empty-state"><i class="fa-solid fa-list-check"></i><span>No jobs require manual application right now.</span></div>`;
        return;
    }
    container.innerHTML = '';
    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'job-card manual-card';

        const applyUrl  = job.application_url || job.link;
        const savedPath = job.tailored_resume_path
            ? `<div class="manual-path"><i class="fa-solid fa-file-lines"></i> ${job.tailored_resume_path}</div>`
            : '';

        card.innerHTML = `
            <div class="card-top">
                <h3>${job.title}</h3>
                ${sourceBadgeHtml(job.source)}
            </div>
            <div class="card-company">
                <i class="fa-regular fa-building"></i>
                <span>${job.company}</span>
                ${job.location ? `<span class="card-location"><i class="fa-solid fa-location-dot"></i>${job.location}</span>` : ''}
            </div>
            <div class="card-chips">
                ${scoreChipHtml(job.match_score)}
                ${timeChipHtml(job.posted_time)}
            </div>
            <div class="manual-actions">
                <a class="btn btn-primary" href="${applyUrl}" target="_blank" rel="noopener">
                    <i class="fa-solid fa-arrow-up-right-from-square"></i> Open Portal
                </a>
                <a class="btn btn-neutral" href="/api/jobs/${job.id}/resume/pdf" target="_blank">
                    <i class="fa-solid fa-file-pdf"></i> PDF
                </a>
                <a class="btn btn-neutral" href="/api/jobs/${job.id}/resume/docx" target="_blank">
                    <i class="fa-solid fa-file-word"></i> DOCX
                </a>
                <button class="btn btn-ghost mark-applied" data-id="${job.id}">
                    <i class="fa-solid fa-check"></i> Mark Applied
                </button>
            </div>
            ${savedPath}
        `;
        container.appendChild(card);
    });

    container.querySelectorAll('.mark-applied').forEach(b => {
        b.addEventListener('click', async (e) => {
            const id  = e.currentTarget.dataset.id;
            const btn = e.currentTarget;
            btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Saving…';
            try {
                await fetch(`/api/external_apply/${id}`, { method: 'POST' });
                loadManualQueue();
                loadStats();
            } catch (err) {
                console.error(err);
                btn.innerHTML = '<i class="fa-solid fa-check"></i> Mark Applied';
            }
        });
    });
}

// ── Session status banner ─────────────────────────────────────────────────

async function pollSessionStatus() {
    const banner = document.getElementById('session-alert');
    if (!banner) return;
    try {
        const res  = await fetch('/api/session_status');
        const data = await res.json();
        const expired = data.expired || [];
        if (expired.length) {
            const msgs = expired.map(p => {
                const info = (data.data && data.data[p]) || {};
                return info.detail || `${p} session expired — run python login_setup.py --platform ${p} to refresh`;
            });
            banner.innerHTML     = msgs.map(m => `<i class="fa-solid fa-triangle-exclamation"></i> ${m}`).join('<br>');
            banner.style.display = 'block';
        } else {
            banner.style.display = 'none';
        }
    } catch (_) {}
}

// ── Modal ─────────────────────────────────────────────────────────────────

function openModal(job) {
    currentJobId       = job.id;
    currentJobLink     = job.link;
    currentApplyType   = job.apply_type || (job.is_easy_apply ? 'easy_apply' : 'company_portal');
    currentRedirectUrl = job.redirect_url || null;

    // Platform + location meta row
    const metaRow = document.getElementById('modal-meta-row');
    if (metaRow) {
        metaRow.innerHTML = sourceBadgeHtml(job.source);
    }

    document.getElementById('modal-title').textContent   = job.title;
    document.getElementById('modal-company').textContent =
        `${job.company}${job.location ? '  ·  ' + job.location : ''}`;
    document.getElementById('modal-score').textContent   = (job.match_score || 0).toFixed(1);
    document.getElementById('modal-rationale').textContent = job.rationale;
    document.getElementById('modal-reqs').textContent      = job.requirements;

    // "View Job" external link
    const viewLink = document.getElementById('modal-view-link');
    if (viewLink) {
        viewLink.href         = job.link || '#';
        viewLink.style.display = job.link ? 'inline-flex' : 'none';
    }

    const aiMessage = job.recruiter_message && job.recruiter_message.trim()
        ? job.recruiter_message.trim()
        : 'Hi Recruiting Team,\n\nI am very interested in this role and believe my experiences strongly align with your requirements.\n\nBest,\nKrishna';
    document.getElementById('modal-message').value        = aiMessage;
    document.getElementById('modal-resume').textContent   = job.tailored_resume;

    const downloadsWrap = document.getElementById('portal-resume-downloads');
    document.getElementById('downloadResumePdf').href  = `/api/jobs/${job.id}/resume/pdf`;
    document.getElementById('downloadResumeDocx').href = `/api/jobs/${job.id}/resume/docx`;

    const approveBtn = document.getElementById('approveBtn');
    hideAnswerFormPanel();

    if (currentApplyType === 'company_portal') {
        approveBtn.innerHTML  = '<i class="fa-solid fa-arrow-up-right-from-square"></i> Open Portal &amp; Mark Applied';
        approveBtn.style.background = '#6366f1';
        downloadsWrap.style.display = 'block';
    } else if (currentApplyType === 'direct_apply') {
        approveBtn.innerHTML  = '<i class="fa-solid fa-paper-plane"></i> Approve &amp; Direct Apply';
        approveBtn.style.background = '';
        downloadsWrap.style.display = 'none';
    } else {
        approveBtn.innerHTML  = '<i class="fa-solid fa-check"></i> Approve &amp; Execute';
        approveBtn.style.background = '';
        downloadsWrap.style.display = 'none';
    }

    document.getElementById('reviewModal').classList.add('active');
}

function closeModal() {
    document.getElementById('reviewModal').classList.remove('active');
    document.getElementById('portal-resume-downloads').style.display = 'none';
    hideAnswerFormPanel();
    currentJobId       = null;
    currentJobLink     = null;
    currentRedirectUrl = null;
}

function showAnswerFormPanel(questions) {
    currentUnansweredQuestions = Array.isArray(questions) ? [...new Set(questions)] : [];
    const panel  = document.getElementById('answerFormPanel');
    const fields = document.getElementById('answerFormFields');
    fields.innerHTML = '';

    currentUnansweredQuestions.forEach((question, idx) => {
        const wrap = document.createElement('div');
        wrap.innerHTML = `
            <label style="display:block;font-size:13px;margin-bottom:6px;color:#d1d5db;">${question}</label>
            <input id="answer-field-${idx}" data-question="${encodeURIComponent(question)}"
                style="width:100%;padding:9px 12px;border-radius:8px;border:1px solid rgba(255,255,255,0.15);
                       background:#111827;color:#fff;font-family:Inter,sans-serif;font-size:13px;" />
        `;
        fields.appendChild(wrap);
    });

    panel.style.display = currentUnansweredQuestions.length ? 'block' : 'none';
}

function hideAnswerFormPanel() {
    currentUnansweredQuestions = [];
    document.getElementById('answerFormPanel').style.display  = 'none';
    document.getElementById('answerFormFields').innerHTML      = '';
}

async function executeCurrentJob() {
    const res = await fetch(`/api/execute/${currentJobId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: document.getElementById('modal-message').value }),
    });
    return res.json();
}

// ── Modal buttons ─────────────────────────────────────────────────────────

document.getElementById('closeModalBtn').addEventListener('click', closeModal);

document.getElementById('approveBtn').addEventListener('click', async (e) => {
    const btn = e.currentTarget;

    if (currentApplyType === 'company_portal') {
        window.open(currentRedirectUrl || currentJobLink, '_blank');
        try { await fetch(`/api/external_apply/${currentJobId}`, { method: 'POST' }); } catch (err) { console.error(err); }
        closeModal(); loadJobs(); loadStats();
        return;
    }

    const origHtml = btn.innerHTML;
    btn.innerHTML  = '<i class="fa-solid fa-spinner fa-spin"></i> Executing…';

    try {
        const data    = await executeCurrentJob();
        const details = data.details || {};
        const dStatus = details.status;

        if (dStatus === 'requires_manual' || dStatus === 'portal_redirect') {
            const url = details.application_url || details.redirect_url;
            if (url) window.open(url, '_blank');
            alert('This role applies on an external company portal. It has been moved to your Manual Queue with the tailored resume attached.');
            closeModal(); loadJobs(); loadManualQueue(); loadStats();
            return;
        }

        if (dStatus === 'needs_answers' && Array.isArray(details.unanswered_questions) && details.unanswered_questions.length > 0) {
            alert('Agent Notice: ' + data.message);
            showAnswerFormPanel(details.unanswered_questions);
            return;
        }

        if (dStatus === 'session_expired') {
            alert('Login session expired: ' + (details.message || data.message));
            pollSessionStatus(); closeModal(); loadJobs(); loadStats();
            return;
        }

        if (data.status !== 'success') {
            alert('Application not completed: ' + (data.message || 'failed'));
            closeModal();
        } else {
            alert(data.message || 'Application submitted.');
            closeModal();
        }
        loadJobs(); loadStats();
    } catch (err) {
        console.error(err);
    } finally {
        btn.innerHTML = origHtml;
    }
});

document.getElementById('saveAnswersBtn').addEventListener('click', async () => {
    const answers = {};
    currentUnansweredQuestions.forEach((question, idx) => {
        const el = document.getElementById(`answer-field-${idx}`);
        const v  = el && el.value ? el.value.trim() : '';
        if (v) answers[question] = v;
    });

    if (!Object.keys(answers).length) {
        alert('Enter at least one answer before retrying.');
        return;
    }

    try {
        await fetch('/api/form_answers', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ answers }),
        });

        hideAnswerFormPanel();
        const data = await executeCurrentJob();

        if (data.status === 'success') {
            alert(data.message || 'Application submitted.');
            closeModal(); loadJobs(); loadStats();
            return;
        }

        const details = data.details || {};
        if (details.status === 'needs_answers' && Array.isArray(details.unanswered_questions) && details.unanswered_questions.length > 0) {
            showAnswerFormPanel(details.unanswered_questions);
            alert('More answers are needed. The agent saved your first set and retried.');
            return;
        }

        alert(data.message || 'Retry completed.');
        closeModal(); loadJobs(); loadStats();
    } catch (err) {
        console.error(err);
        alert('Failed to save answers or retry application.');
    }
});

document.getElementById('cancelAnswersBtn').addEventListener('click', hideAnswerFormPanel);

document.getElementById('rejectBtn').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Rejecting…';
    try {
        await fetch(`/api/reject/${currentJobId}`, { method: 'POST' });
        closeModal(); loadJobs(); loadStats();
    } catch (err) {
        console.error(err);
    } finally {
        btn.innerHTML = '<i class="fa-solid fa-xmark"></i> Reject';
    }
});

// ── Action button listeners ───────────────────────────────────────────────

document.getElementById('discoverBtn').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    if (btn.dataset.running) return;
    btn.dataset.running = '1';
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Scanning…';

    try {
        await fetch('/api/discover', { method: 'POST' });

        let attempts = 0;
        const poll = setInterval(async () => {
            attempts++;
            await loadJobs();
            await loadStats();
            if (attempts >= 24) {
                clearInterval(poll);
                btn.innerHTML = '<i class="fa-solid fa-magnifying-glass"></i> <span>Scan &amp; Discover</span>';
                delete btn.dataset.running;
            }
        }, 10000);
    } catch (err) {
        console.error(err);
        btn.innerHTML = '<i class="fa-solid fa-magnifying-glass"></i> <span>Scan &amp; Discover</span>';
        delete btn.dataset.running;
    }
});

document.getElementById('discoverNowBtn').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    if (btn.dataset.running) return;
    btn.dataset.running = '1';
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Rescanning…';
    try {
        const res  = await fetch('/api/discover_now', { method: 'POST' });
        const data = await res.json();
        alert(data.message || 'Rescan finished.');
        await loadJobs(); await loadStats();
    } catch (err) {
        console.error(err);
        alert('Rescan failed. Check backend logs.');
    } finally {
        btn.innerHTML = '<i class="fa-solid fa-rotate"></i> <span>Rescan Now (.env)</span>';
        delete btn.dataset.running;
    }
});

document.getElementById('refreshMetaBtn').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    if (btn.dataset.running) return;
    btn.dataset.running = '1';
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Refreshing…';
    try {
        const res    = await fetch('/api/refresh_inbox_metadata', { method: 'POST' });
        const data   = await res.json();
        const report = (data && data.data) || {};
        alert(`Refreshed metadata. Checked: ${report.checked || 0}, Updated: ${report.updated || 0}`);
        await loadJobs(); await loadStats();
    } catch (err) {
        console.error(err);
        alert('Metadata refresh failed. Check backend logs.');
    } finally {
        btn.innerHTML = '<i class="fa-solid fa-clock-rotate-left"></i> <span>Refresh Inbox Dates</span>';
        delete btn.dataset.running;
    }
});

// ── Agent status polling ──────────────────────────────────────────────────

const _statusDot  = document.getElementById('agent-status-dot');
const _statusText = document.getElementById('agent-status-text');

async function pollAgentStatus() {
    try {
        const res  = await fetch('/api/status');
        const data = await res.json();
        const s    = data.data || {};
        const phase = s.phase || 'idle';
        _statusText.textContent = s.message || 'Ready';
        _statusDot.style.background =
            phase === 'discovering' ? '#f59e0b' :
            phase === 'applying'    ? '#10b981' : '#6ee7b7';
    } catch (_) {
        _statusText.textContent     = 'Backend unreachable';
        _statusDot.style.background = '#ef4444';
    }
}

// ── Boot ──────────────────────────────────────────────────────────────────

loadJobs();
loadConfig();
loadStats();
pollSessionStatus();
pollAgentStatus();

setInterval(pollSessionStatus, 12000);
setInterval(pollAgentStatus,   4000);
