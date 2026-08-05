/* ─── RepoLens Frontend – Shared API + Utilities ─── */

// Use window origin for API calls, falling back to localhost if opened as a local file.
const API_BASE = window.location.protocol === 'file:' ? 'http://127.0.0.1:8000/api/v1' : '/api/v1';

/* ───────── API helpers ───────── */

async function apiFetch(path, opts = {}) {
    const { headers: optionHeaders = {}, ...requestOptions } = opts;
    const res = await fetch(`${API_BASE}${path}`, {
        ...requestOptions,
        headers: { "Content-Type": "application/json", ...optionHeaders },
    });
    const data = await res.json().catch(() => null);
    if (!res.ok) {
        const detail = data?.detail ?? data?.error ?? data;
        let msg = res.statusText || `Request failed (${res.status})`;
        if (typeof detail === "string") {
            msg = detail;
        } else if (Array.isArray(detail)) {
            msg = detail.map(item => item?.msg || String(item)).join("; ");
        } else if (detail && typeof detail === "object") {
            msg = detail.error || detail.message || msg;
        }
        throw new Error(msg);
    }
    return data;
}

async function fetchRepos(status, search, limit = 50, offset = 0) {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (search) params.set("search", search);
    params.set("limit", limit);
    params.set("offset", offset);
    return apiFetch(`/repositories?${params}`);
}

async function fetchRepo(id) {
    return apiFetch(`/repositories/${id}`);
}

async function createRepo(repoUrl, branch = "main", name = null) {
    let url = repoUrl.trim();
    if (!url.startsWith("http://") && !url.startsWith("https://")) {
        url = `https://github.com/${url.replace(/^\/+/, '')}`;
    }
    const body = { repo_url: url, branch };
    if (name) body.name = name;
    return apiFetch("/repositories", {
        method: "POST",
        body: JSON.stringify(body),
    });
}

async function deleteRepo(id) {
    return apiFetch(`/repositories/${id}`, { method: "DELETE" });
}

async function reanalyzeRepo(id) {
    return apiFetch(`/repositories/${id}`, {
        method: "PUT",
        body: JSON.stringify({ action: "reanalyze" }),
    });
}

async function askQuestion(repoId, question) {
    return apiFetch(`/repositories/${repoId}/questions`, {
        method: "POST",
        body: JSON.stringify({ question }),
    });
}

async function askAgentQuestion(repoId, question) {
    return apiFetch(`/repositories/${repoId}/agent/questions`, {
        method: "POST",
        body: JSON.stringify({ question }),
    });
}

async function fetchCapabilities() {
    return apiFetch("/capabilities");
}

async function fetchQuestion(id) {
    return apiFetch(`/questions/${id}`);
}

async function fetchQuestionHistory(repoId, limit = 20, offset = 0) {
    return apiFetch(`/repositories/${repoId}/questions?limit=${limit}&offset=${offset}`);
}

/* ───────── Markdown renderer (lightweight) ───────── */

function renderMarkdown(text) {
    if (!text) return "<p>No content.</p>";
    // Escape model output first. Markdown formatting is then applied only to
    // the safe text, so repository content cannot inject HTML into the UI.
    let html = escapeHtml(text)
        // Code blocks
        .replace(/```(\w*)\n([\s\S]*?)```/g, (_, lang, code) =>
            `<pre><code class="language-${lang}">${code.trim()}</code></pre>`)
        // Inline code
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        // Headers
        .replace(/^#### (.+)$/gm, "<h4>$1</h4>")
        .replace(/^### (.+)$/gm, "<h3>$1</h3>")
        .replace(/^## (.+)$/gm, "<h2>$1</h2>")
        .replace(/^# (.+)$/gm, "<h1>$1</h1>")
        // Separators and numbered steps
        .replace(/^---$/gm, "<hr>")
        .replace(/^(\d+)\.\s+(.+)$/gm, '<div class="md-step"><span>$1</span><div>$2</div></div>')
        // Bold
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        // Italic
        .replace(/\*(.+?)\*/g, "<em>$1</em>")
        // Unordered lists
        .replace(/^[-*] (.+)$/gm, "<li>$1</li>")
        // Line breaks → paragraphs
        .split("\n\n").map(block => {
            block = block.trim();
            if (!block) return "";
            if (block.startsWith("<h") || block.startsWith("<pre") || block.startsWith("<li") || block.startsWith("<hr") || block.startsWith("<div class=\"md-step")) return block;
            return `<p>${block}</p>`;
        }).join("\n");
    
    // Wrap consecutive <li> in <ul>
    html = html.replace(/(<li>.*?<\/li>\n?)+/g, match => `<ul>${match}</ul>`);
    return html;
}

function escapeHtml(str) {
    return str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/* ───────── Toast notifications ───────── */

function showToast(message, type = "info") {
    let toast = document.getElementById("app-toast");
    if (!toast) {
        toast = document.createElement("div");
        toast.id = "app-toast";
        toast.className = "toast";
        document.body.appendChild(toast);
    }
    toast.textContent = message;
    toast.className = `toast ${type}`;
    requestAnimationFrame(() => toast.classList.add("show"));
    setTimeout(() => toast.classList.remove("show"), 3500);
}

/* ───────── Time formatting ───────── */

function timeAgo(dateStr) {
    const now = new Date();
    const d = new Date(dateStr);
    const secs = Math.floor((now - d) / 1000);
    if (secs < 60) return `${secs}s ago`;
    const mins = Math.floor(secs / 60);
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const days = Math.floor(hrs / 24);
    return `${days}d ago`;
}

function initSidebarToggle() {
    const toggleBtn = document.getElementById("sidebar-toggle");
    const sidebar = document.querySelector("aside");
    if (!sidebar) return;

    const icon = toggleBtn?.querySelector(".material-symbols-outlined");
    const desktopQuery = window.matchMedia("(min-width: 768px)");

    function applyDesktopState(collapsed) {
        sidebar.classList.toggle("sidebar-collapsed", collapsed);
        toggleBtn?.setAttribute("aria-expanded", String(!collapsed));
        toggleBtn?.setAttribute(
            "aria-label",
            collapsed ? "Expand sidebar" : "Collapse sidebar"
        );
        if (icon) icon.textContent = collapsed ? "menu_open" : "menu";
    }

    function closeMobileSidebar() {
        sidebar.classList.remove("sidebar-mobile-open");
        document.body.classList.remove("sidebar-mobile-active");
        toggleBtn?.setAttribute("aria-expanded", "false");
    }

    applyDesktopState(
        desktopQuery.matches
            && localStorage.getItem("repolens_sidebar_collapsed") === "true"
    );

    if (toggleBtn) {
        toggleBtn.addEventListener("click", () => {
            if (!desktopQuery.matches) {
                const isOpen = sidebar.classList.toggle("sidebar-mobile-open");
                document.body.classList.toggle("sidebar-mobile-active", isOpen);
                toggleBtn.setAttribute("aria-expanded", String(isOpen));
                return;
            }

            const collapsed = !sidebar.classList.contains("sidebar-collapsed");
            applyDesktopState(collapsed);
            localStorage.setItem("repolens_sidebar_collapsed", String(collapsed));
        });
    }

    sidebar.querySelectorAll("a").forEach(link => {
        link.addEventListener("click", () => {
            if (!desktopQuery.matches) closeMobileSidebar();
        });
    });

    desktopQuery.addEventListener("change", event => {
        closeMobileSidebar();
        applyDesktopState(
            event.matches
                && localStorage.getItem("repolens_sidebar_collapsed") === "true"
        );
    });
}

function initSidebarNav() {
    const currentPage = window.location.pathname.split("/").pop() || "index.html";
    document.querySelectorAll("[data-nav]").forEach(link => {
        if (link.dataset.nav === currentPage) {
            link.setAttribute("aria-current", "page");
        } else {
            link.removeAttribute("aria-current");
        }
    });
}

document.addEventListener("DOMContentLoaded", () => {
    initSidebarNav();
    initSidebarToggle();
});
