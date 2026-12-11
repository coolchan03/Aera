/*
 * Aera company setup wizard: the step model and its checks (redesign spec 22).
 *
 * Pure data and functions, no DOM. auth.js draws the steps and posts the
 * answers to the existing POST /api/auth/setup; nothing here changes what that
 * endpoint accepts. Loaded before auth.js in index.html, and run under node by
 * tests/js/setup_wizard.test.cjs.
 */
(function (root) {
    "use strict";

    var MIN_PASSWORD_LEN = 8;
    var EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

    var STEPS = [
        { id: "company", title: "Company" },
        { id: "accounting", title: "Accounting" },
        { id: "security", title: "Security" },
        { id: "review", title: "Review" },
    ];

    function blank(value) {
        return value === undefined || value === null || String(value).trim() === "";
    }

    function fail(field, message) {
        return { ok: false, field: field, message: message };
    }

    // Checks one step against the answers so far. Returns { ok: true } or
    // { ok: false, field, message } naming the first field to fix.
    function validateStep(index, values) {
        var v = values || {};
        var step = STEPS[index] && STEPS[index].id;
        if (step === "company") {
            if (blank(v.company_name)) return fail("company_name", "Enter the company name.");
            if (blank(v.operator_name)) return fail("operator_name", "Enter your name.");
            if (blank(v.operator_email)) return fail("operator_email", "Enter your email.");
            if (!EMAIL_RE.test(String(v.operator_email).trim()))
                return fail("operator_email", "Enter an email address like name@example.com.");
            if (!blank(v.company_email) && !EMAIL_RE.test(String(v.company_email).trim()))
                return fail("company_email", "Enter the company email as an address like name@example.com, or leave it blank.");
            return { ok: true };
        }
        if (step === "security") {
            if (String(v.password || "").length < MIN_PASSWORD_LEN)
                return fail("password", "Password must be at least " + MIN_PASSWORD_LEN + " characters.");
            if (v.password !== v.password_confirm)
                return fail("password_confirm", "Passwords do not match.");
            return { ok: true };
        }
        // accounting and review have nothing to check beyond what is shown
        return { ok: true };
    }

    // The first step, from 0, whose answers fail; -1 when all pass.
    function firstInvalidStep(values) {
        for (var i = 0; i < STEPS.length - 1; i++) {
            if (!validateStep(i, values).ok) return i;
        }
        return -1;
    }

    // Read-only rows for the review step: [label, shown value].
    function summary(values) {
        var v = values || {};
        var rows = [
            ["Company name", v.company_name],
            ["Company email", v.company_email],
            ["Legal entity", v.entity_label],
            ["Your name", v.operator_name],
            ["Your email", v.operator_email],
            ["Account numbers", v.use_account_numbers === false ? "Off" : "On"],
            ["Password", blank(v.password) ? "" : "Set"],
            ["Encryption", v.encrypt ? "This company file is encrypted" : "Not encrypted"],
        ];
        return rows.map(function (row) {
            return [row[0], blank(row[1]) ? "Not given" : String(row[1])];
        });
    }

    var api = {
        STEPS: STEPS,
        MIN_PASSWORD_LEN: MIN_PASSWORD_LEN,
        validateStep: validateStep,
        firstInvalidStep: firstInvalidStep,
        summary: summary,
    };

    if (typeof module !== "undefined" && module.exports) module.exports = api;
    root.SetupWizard = api;
})(typeof window !== "undefined" ? window : globalThis);
