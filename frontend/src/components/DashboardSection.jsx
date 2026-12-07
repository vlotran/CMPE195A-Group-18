import React, { useId } from "react";
import "../styles/dashboardSection.css";

/**
 * One titled block of the Dashboard:
 *
 *     "Section name"
 *     (divider)
 *      ...childrens
 *
 * Colors come from theme variables (--text, --accent, --fg-rgb), so the title
 * and divider switch with light / dark mode.
 *
 * `actions` (optional) sits on the right of the title, e.g. the Sensors
 * section's °C|°F and air sensor switches. It wraps under the title on
 * narrow screens.
 *
 * `className` is a modifier (e.g. "dashboard-section--air") that
 * dashboardEnter.css uses to time each section's entrance animation.
 */
function DashboardSection({ title, actions = null, className = "", children }) {
    const headingId = useId();
    return (
        <section className={`dashboard-section ${className}`.trim()} aria-labelledby={headingId}>
            <header className="dashboard-section-header">
                <div className="dashboard-section-title-row">
                    <h2 className="dashboard-section-title" id={headingId}>{title}</h2>
                    {actions && <div className="dashboard-section-actions">{actions}</div>}
                </div>
                <div className="dashboard-section-divider" aria-hidden="true" />
            </header>
            {children}
        </section>
    );
}

export default DashboardSection;