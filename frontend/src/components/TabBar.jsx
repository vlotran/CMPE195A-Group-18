/**
 * Tab switcher to switch between Dashboard, Settings, Appearance and Account
 * 
 * Props:
 *  - activeTab: "dashboard" | "settings" | "appearance" | "account"
 *  - onTabChange: function(tabName)
 *
 * Hovering a tab (or focusing it with the keyboard) shows a tooltip under it
 * saying what that page is for. The tooltip is a sibling of the button, not
 * inside it, so screen readers read it as a description (aria-describedby)
 * instead of as part of the tab's name.
 */

import React from "react";
import "../styles/tabBar.css";

const TABS = [
    { id: "dashboard",  label: "Dashboard",  description: "Live camera, device controls, sensor readings and 24-hour charts" },
    { id: "settings",   label: "Settings",   description: "Manage your threshold profiles and choose which one to use" },
    { id: "appearance", label: "Appearance", description: "App theme, sensor readings and the temperature unit (°C or °F)" },
    { id: "account",    label: "Account",    description: "Your account's information and management options" },
];

function TabBar({ activeTab, onTabChange }) {
    return (
        <nav className="tab-bar">
            {TABS.map((tab) => {
                const tooltipId = `tab-tooltip-${tab.id}`;
                return (
                    <div className="tab-item" key={tab.id}>
                        <button
                            type="button"
                            className={`tab-btn ${activeTab === tab.id ? "active" : ""}`}
                            onClick={() => onTabChange(tab.id)}
                            aria-current={activeTab === tab.id ? "page" : undefined}
                            aria-describedby={tooltipId}
                        >
                            {tab.label}
                        </button>
                        <span className="tab-tooltip" id={tooltipId} role="tooltip">
                            {tab.description}
                        </span>
                    </div>
                );
            })}
        </nav>
    );
}

export default TabBar;