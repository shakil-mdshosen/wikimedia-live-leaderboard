/* Shared helpers for all pages (home, event, dashboard, edit). */

// ---- Theme: "system" (default, follows the device), "light" or "dark" ----
// Runs immediately (this script is loaded in <head>) so the right theme is
// applied before the page paints, with no flash of the other theme.
(function () {
    const KEY = 'theme-preference';
    const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
    const getPref = () => {
        try { const v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : 'system'; }
        catch (e) { return 'system'; }
    };
    const resolve = (pref) => pref === 'system' ? (media && media.matches ? 'light' : 'dark') : pref;
    const apply = () => {
        const pref = getPref();
        document.documentElement.dataset.theme = resolve(pref);
        document.documentElement.dataset.themePref = pref;
        document.dispatchEvent(new CustomEvent('themechange', { detail: { pref, theme: resolve(pref) } }));
    };
    window.getThemePreference = getPref;
    window.setThemePreference = (pref) => {
        try {
            if (pref === 'system') localStorage.removeItem(KEY);
            else localStorage.setItem(KEY, pref);
        } catch (e) {}
        apply();
    };
    // Follow the device when it switches (e.g. automatic dark mode at night).
    if (media) {
        const onChange = () => {
            if (getPref() === 'system' && document.documentElement.dataset.theme !== resolve('system')) apply();
        };
        media.addEventListener ? media.addEventListener('change', onChange) : media.addListener(onChange);
        // Some browsers don't report the change to a background tab; check
        // again when the tab comes back into view.
        window.addEventListener('focus', onChange);
        document.addEventListener('visibilitychange', () => { if (!document.hidden) onChange(); });
    }
    // Keep other open tabs in sync.
    window.addEventListener('storage', (e) => { if (e.key === KEY) apply(); });
    apply();
})();

(function () {
    // ---- Icons (Lucide-style, inline SVG paths) ----
    const ICONS = {
        plus: '<path d="M12 5v14M5 12h14"/>',
        home: '<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
        grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
        logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
        search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
        calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
        clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
        globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
        user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
        users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
        edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4z"/>',
        trash: '<path d="M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>',
        eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
        external: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
        x: '<path d="M18 6 6 18M6 6l12 12"/>',
        check: '<path d="M20 6 9 17l-5-5"/>',
        alert: '<circle cx="12" cy="12" r="9"/><path d="M12 8v4M12 16h.01"/>',
        activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
        hourglass: '<path d="M5 22h14M5 2h14M17 22v-4.17a2 2 0 0 0-.59-1.42L12 12l-4.41 4.41A2 2 0 0 0 7 17.83V22M7 2v4.17a2 2 0 0 0 .59 1.42L12 12l4.41-4.41A2 2 0 0 0 17 6.17V2"/>',
        flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1zM4 22v-7"/>',
        trophy: '<path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6M18 9h1.5a2.5 2.5 0 0 0 0-5H18M4 22h16M10 14.66V17c0 .55-.47.98-.97 1.21C7.85 18.75 7 20.24 7 22M14 14.66V17c0 .55.47.98.97 1.21C16.15 18.75 17 20.24 17 22M18 2H6v7a6 6 0 0 0 12 0z"/>',
        refresh: '<path d="M21 12a9 9 0 1 1-2.64-6.36L21 8"/><path d="M21 3v5h-5"/>',
        settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
        link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
        columns: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18M15 3v18"/>',
        chevronLeft: '<path d="m15 18-6-6 6-6"/>',
        inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
        userPlus: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M19 8v6M22 11h-6"/>',
        sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
        moon: '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
        monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
        arrowRight: '<path d="M5 12h14M13 6l6 6-6 6"/>',
        login: '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><path d="m10 17 5-5-5-5"/><path d="M15 12H3"/>',
        upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>',
        file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M12 18v-6M9 15h6"/>',
        text: '<path d="M4 7V4h16v3M9 20h6M12 4v16"/>',
        bytes: '<path d="m18 16 4-4-4-4M6 8l-4 4 4 4M14.5 4l-5 16"/>',
        maximize: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
        minimize: '<path d="M8 3v3a2 2 0 0 1-2 2H3M21 8h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3M16 21v-3a2 2 0 0 1 2-2h3"/>',
        up: '<path d="m18 15-6-6-6 6"/>',
        down: '<path d="m6 9 6 6 6-6"/>',
        copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    };
    window.icon = (name, cls = '') =>
        `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ''}</svg>`;

    // Replace <i data-icon="name"></i> placeholders in static markup.
    window.hydrateIcons = (root = document) => {
        root.querySelectorAll('i[data-icon]').forEach(el => {
            el.outerHTML = icon(el.dataset.icon, el.className || '');
        });
    };

    // ---- HTML escaping (usernames/event names come from users) ----
    window.esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));

    window.initials = (name) => {
        const parts = String(name || '?').trim().split(/[\s_\-.]+/).filter(Boolean);
        return ((parts[0]?.[0] || '?') + (parts[1]?.[0] || '')).toUpperCase();
    };

    window.fmtNum = (n) => Number(n || 0).toLocaleString();

    // ---- Event time helpers ----
    // Event times are stored as Bangladesh local time (UTC+6) without a zone,
    // the same convention the rest of the app uses.
    const BD_OFFSET_MS = 6 * 60 * 60 * 1000;
    window.bdToMs = (t) => new Date(String(t).slice(0, 19) + 'Z').getTime() - BD_OFFSET_MS;

    window.eventStatus = (e) => {
        const now = Date.now();
        const start = bdToMs(e.start_time), end = bdToMs(e.end_time);
        if (now < start) return 'upcoming';
        if (now > end) return 'ended';
        return 'live';
    };

    window.eventProgress = (e) => {
        const start = bdToMs(e.start_time), end = bdToMs(e.end_time);
        if (!(end > start)) return 0;
        return Math.max(0, Math.min(1, (Date.now() - start) / (end - start)));
    };

    window.statusBadge = (status) => ({
        live: '<span class="badge badge-live">Live</span>',
        upcoming: '<span class="badge badge-upcoming">Upcoming</span>',
        ended: '<span class="badge badge-ended">Ended</span>',
    }[status] || '');

    // Format the stored wall-clock time as-is (no timezone shifting).
    window.fmtDate = (t, withTime = true) => {
        const s = String(t);
        const d = new Date(Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10), +s.slice(11, 13) || 0, +s.slice(14, 16) || 0));
        const opts = { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' };
        if (withTime) Object.assign(opts, { hour: '2-digit', minute: '2-digit' });
        return d.toLocaleString(undefined, opts);
    };

    // Start and end dates without repeating the shared parts ("Jan 3 – 10, 2027").
    window.fmtRange = (start, end) => {
        const day = (t) => { const s = String(t); return new Date(Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10))); };
        const fmt = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
        try { return fmt.formatRange(day(start), day(end)); }
        catch (e) { return `${fmtDate(start, false)} – ${fmtDate(end, false)}`; }
    };

    // "a, b, c" -> ['a', 'b', 'c'] (target wikis, columns)
    window.splitList = (s) => String(s || '').split(',').map(v => v.trim()).filter(Boolean);

    window.relTime = (ms) => {
        const diff = ms - Date.now();
        const abs = Math.abs(diff);
        const units = [['day', 864e5], ['hour', 36e5], ['minute', 6e4]];
        const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
        for (const [u, size] of units) {
            if (abs >= size || u === 'minute') return rtf.format(Math.round(diff / size), u);
        }
    };

    // Short unit shown after a score. Keys match the API's ranking_metric and
    // the leaderboard entry fields.
    window.RANK_UNITS = {
        total_edits: 'edits',
        articles_created: 'articles',
        words_created: 'words',
    };

    // ---- Toasts ----
    window.showToast = (message, isError = false) => {
        let stack = document.querySelector('.toast-stack');
        if (!stack) {
            stack = document.createElement('div');
            stack.className = 'toast-stack';
            stack.setAttribute('aria-live', 'polite');
            document.body.appendChild(stack);
        }
        const t = document.createElement('div');
        t.className = 'toast' + (isError ? ' error' : '');
        t.innerHTML = `<span class="ti">${icon(isError ? 'alert' : 'check', 'i-sm')}</span><span>${esc(message)}</span>`;
        stack.appendChild(t);
        setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 220); }, 3200);
    };

    // ---- Topbar user chip ----
    window.renderUserChip = (user) => {
        const el = document.getElementById('userChip');
        if (!el || !user) return;
        el.innerHTML = `
            <div class="meta">
                <div class="name">${esc(user.username)}</div>
                <div class="role">${user.role === 'superadmin' ? 'Superadmin' : 'Event organizer'}</div>
            </div>
            <span class="avatar" title="${esc(user.username)}">${esc(initials(user.username))}</span>`;
        el.classList.remove('hidden');
    };

    // ---- Theme switcher (added to every page's top bar) ----
    const THEME_OPTIONS = [
        ['system', 'monitor', 'System', 'Match this device'],
        ['light', 'sun', 'Light', ''],
        ['dark', 'moon', 'Dark', ''],
    ];
    function mountThemeSwitcher() {
        const spacer = document.querySelector('.topbar-spacer');
        if (!spacer || document.getElementById('themeMenu')) return;
        const wrap = document.createElement('div');
        wrap.className = 'theme-switch';
        wrap.id = 'themeMenu';
        wrap.innerHTML = `
            <button type="button" class="icon-btn" id="themeBtn" aria-haspopup="menu" aria-expanded="false"></button>
            <div class="theme-pop" role="menu" aria-label="Theme" hidden>
                <div class="theme-pop-title">Appearance</div>
                ${THEME_OPTIONS.map(([v, ic, label, sub]) => `
                    <button type="button" role="menuitemradio" class="theme-opt" data-theme-opt="${v}">
                        ${icon(ic, 'i-sm')}<span>${label}${sub ? `<small>${sub}</small>` : ''}</span>
                        <span class="tick">${icon('check', 'i-sm')}</span>
                    </button>`).join('')}
            </div>`;
        spacer.after(wrap);

        const btn = wrap.querySelector('#themeBtn');
        const pop = wrap.querySelector('.theme-pop');
        const sync = () => {
            const pref = getThemePreference();
            const theme = document.documentElement.dataset.theme;
            const current = THEME_OPTIONS.find(o => o[0] === pref);
            // The button shows the theme in use; the menu marks the choice.
            btn.innerHTML = icon(theme === 'light' ? 'sun' : 'moon');
            const label = `Theme: ${current[2]}${pref === 'system' ? ` (${theme})` : ''}`;
            btn.title = label;
            btn.setAttribute('aria-label', label);
            wrap.querySelectorAll('.theme-opt').forEach(o => {
                const on = o.dataset.themeOpt === pref;
                o.classList.toggle('active', on);
                o.setAttribute('aria-checked', on);
            });
        };
        const close = () => { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); };
        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            pop.hidden = !pop.hidden;
            btn.setAttribute('aria-expanded', String(!pop.hidden));
            if (!pop.hidden) pop.querySelector('.theme-opt.active')?.focus();
        });
        wrap.querySelectorAll('.theme-opt').forEach(o => o.addEventListener('click', () => {
            setThemePreference(o.dataset.themeOpt);
            close();
            btn.focus();
        }));
        document.addEventListener('click', (e) => { if (!wrap.contains(e.target)) close(); });
        wrap.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') { close(); btn.focus(); }
            if (!pop.hidden && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
                e.preventDefault();
                const opts = [...pop.querySelectorAll('.theme-opt')];
                const i = opts.indexOf(document.activeElement);
                opts[(i + (e.key === 'ArrowDown' ? 1 : opts.length - 1)) % opts.length].focus();
            }
        });
        document.addEventListener('themechange', sync);
        sync();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mountThemeSwitcher);
    else mountThemeSwitcher();

    window.logout = async () => {
        await fetch('/oauth/logout', { method: 'POST' });
        window.location.href = '/';
    };

    // ---- Wiki tag input: keeps a hidden comma-separated <input> in sync ----
    window.TagInput = function (container, hiddenInput) {
        const text = container.querySelector('input');
        let tags = [];
        const sync = () => {
            hiddenInput.value = tags.join(', ');
            hiddenInput.dispatchEvent(new Event('input', { bubbles: true }));
        };
        const render = () => {
            container.querySelectorAll('.tag').forEach(t => t.remove());
            tags.forEach((tag, i) => {
                const el = document.createElement('span');
                el.className = 'tag';
                el.innerHTML = `${esc(tag)}<button type="button" aria-label="Remove ${esc(tag)}">${icon('x', 'i-sm')}</button>`;
                el.querySelector('button').onclick = () => { tags.splice(i, 1); render(); sync(); };
                container.insertBefore(el, text);
            });
            text.placeholder = tags.length ? '' : 'e.g. bn.wikipedia.org — press Enter';
        };
        const add = (raw) => {
            raw.split(/[,\s]+/).map(s => s.trim().replace(/^https?:\/\//, '').replace(/\/.*$/, '')).filter(Boolean)
                .forEach(v => { if (!tags.includes(v)) tags.push(v); });
            render(); sync();
        };
        text.addEventListener('keydown', (e) => {
            if ((e.key === 'Enter' || e.key === ',' || e.key === ' ') && text.value.trim()) {
                e.preventDefault(); add(text.value); text.value = '';
            } else if (e.key === 'Backspace' && !text.value && tags.length) {
                tags.pop(); render(); sync();
            }
        });
        text.addEventListener('blur', () => { if (text.value.trim()) { add(text.value); text.value = ''; } });
        text.addEventListener('paste', (e) => {
            const data = (e.clipboardData || window.clipboardData).getData('text');
            if (/[,\s]/.test(data)) { e.preventDefault(); add(data); }
        });
        container.addEventListener('click', (e) => { if (e.target === container) text.focus(); });
        this.set = (value) => { tags = []; add(value || ''); };
        this.flush = () => { if (text.value.trim()) { add(text.value); text.value = ''; } };
    };
})();
