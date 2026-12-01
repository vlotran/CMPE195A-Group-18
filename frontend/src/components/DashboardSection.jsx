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
 * `className` is a modifier (e.g. "dashboard-section--air") that
 * dashboardEnter.css uses to time each section's entrance animation.
 */
function DashboardSection({ title, className = "", children }) {
    const headingId = useId();
    return (
        <section className={`dashboard-section ${className}`.trim()} aria-labelledby={headingId}>
            <header className="dashboard-section-header">
                <h2 className="dashboard-section-title" id={headingId}>{title}</h2>
                <div className="dashboard-section-divider" aria-hidden="true" />
            </header>
            {children}
        </section>
    );
}

export default DashboardSection;