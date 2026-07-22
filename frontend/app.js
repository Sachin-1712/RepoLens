/* ─── RepoLens Frontend – Shared API + Utilities ─── */

const API_BASE = "/api/v1";

/* ───────── API helpers ───────── */

async function apiFetch(path, opts = {}) {
    const res = await fetch(`${API_BASE}${path}`, {
        headers: { "Content-Type": "application/json", ...opts.headers },
        ...opts,
    });
    const data = await res.json().catch(() => null);
    if (!res.ok) {
        const msg = data?.detail?.error || data?.detail || res.statusText;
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
    const body = { repo_url: repoUrl, branch };
    if (name) body.name = name;
    return apiFetch("/repositories", {
        method: "POST",
        body: JSON.stringify(body),
    });
}

async function deleteRepo(id) {
    return apiFetch(`/repositories/${id}`, { method: "DELETE" });
}

async function askQuestion(repoId, question) {
    return apiFetch(`/repositories/${repoId}/questions`, {
        method: "POST",
        body: JSON.stringify({ question }),
    });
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
    let html = text
        // Code blocks
        .replace(/```(\w*)\n([\s\S]*?)```/g, (_, lang, code) =>
            `<pre><code class="language-${lang}">${escapeHtml(code.trim())}</code></pre>`)
        // Inline code
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        // Headers
        .replace(/^### (.+)$/gm, "<h3>$1</h3>")
        .replace(/^## (.+)$/gm, "<h2>$1</h2>")
        .replace(/^# (.+)$/gm, "<h1>$1</h1>")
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
            if (block.startsWith("<h") || block.startsWith("<pre") || block.startsWith("<li")) return block;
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

/* ───────── Sidebar active link ───────── */

function initSidebarNav() {
    const currentPage = window.location.pathname.split("/").pop() || "index.html";
    document.querySelectorAll("[data-nav]").forEach(link => {
        const target = link.dataset.nav;
        if (target === currentPage) {
            link.classList.add("text-[#cebdff]", "font-bold", "border-l-2", "border-[#cebdff]");
            link.classList.remove("opacity-60");
        } else {
            link.classList.remove("text-[#cebdff]", "font-bold", "border-l-2", "border-[#cebdff]");
            link.classList.add("opacity-60");
        }
    });
}

document.addEventListener("DOMContentLoaded", initSidebarNav);
