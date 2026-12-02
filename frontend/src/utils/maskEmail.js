/**
 * Hide most of an email for display, keeping the end of the name and the domain:
 *   "thai.nguyenasds@gmail.com" -> "***********asds@gmail.com"
 * Short names keep only their last letter ("abc@x.com" -> "**c@x.com").
 */
export function maskEmail(email) {
    const value = String(email || "").trim();
    const at = value.lastIndexOf("@");
    if (at < 1) return value;              // not an email: show as typed
    const name = value.slice(0, at);
    const domain = value.slice(at);        // includes "@"
    const keep = name.length > 4 ? 4 : name.length > 1 ? 1 : 0;
    return "*".repeat(name.length - keep) + name.slice(name.length - keep) + domain;
}
