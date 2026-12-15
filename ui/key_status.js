// The API key tab's Status line: whether the saved key works, the plan behind it by the API's own name, and how
// much of its quota is used, from the add-on's status endpoint, which asks InternetData without spending a lookup.

class KeyStatus {
    constructor(globalConfig, el, data, setValue, util) {
        this.el = el;
    }

    render() {
        this.show("Checking the saved key…", "pending");
        const locale = window.location.pathname.split("/")[1] || "en-US";
        fetch(`/${locale}/splunkd/__raw/services/internetdata/status?output_mode=json`, { credentials: "same-origin" })
            .then((response) => response.json())
            .then((answer) => this.show(...describe(answer.entry[0].content)))
            .catch(() => this.show("The status couldn't be read. Searches still use the saved key.", "unknown"));
        return this;
    }

    show(text, state) {
        const colors = { ok: "#1A7F37", bad: "#C62828", pending: "#5C6773", unknown: "#5C6773" };
        this.el.innerHTML = "";
        const line = document.createElement("div");
        line.style.cssText = `padding:6px 0;font-size:14px;color:${colors[state]}`;
        line.textContent = text;
        this.el.appendChild(line);
    }
}

function describe(status) {
    if (!status.configured) {
        return ["No key saved yet. Paste one above and save.", "pending"];
    }
    if (status.error) {
        return [`InternetData refused the saved key: ${status.error}`, "bad"];
    }
    const parts = [`Connected${status.plan ? `, on the ${status.plan} plan` : ""}.`];
    if (status.quota) {
        const used = Number(status.used || 0).toLocaleString();
        parts.push(`${used} of ${Number(status.quota).toLocaleString()} lookups used`);
        if (status.window_end) {
            const resets = new Date(status.window_end).toLocaleDateString(undefined, { month: "short", day: "numeric" });
            parts[parts.length - 1] += `, until the quota resets on ${resets}.`;
        }
    }
    return [parts.join(" "), "ok"];
}

export default KeyStatus;
