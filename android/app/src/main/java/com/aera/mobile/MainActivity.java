package com.aera.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.os.Bundle;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MenuItem;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Aera Mobile: a companion app for the Aera desktop two-way sync.
 *
 * Open a sync file exported by Aera, view the dashboard, accounts, invoices, bills and payroll,
 * add, edit and delete transactions offline, then export the sync file back to Aera. All figures
 * come from the opened file; the app has no internet permission.
 */
public class MainActivity extends Activity {
    private static final int REQ_OPEN = 1001;
    private static final int REQ_SAVE = 1002;
    private static final String[] TAB_LABELS = {"Dashboard", "Transactions", "Accounts", "Sales",
            "Payroll", "Sync"};
    private static final int[] TAB_ICONS = {R.drawable.ic_dashboard, R.drawable.ic_transactions,
            R.drawable.ic_accounts, R.drawable.ic_sales, R.drawable.ic_payroll, R.drawable.ic_sync};
    private static final String[] ACCOUNT_TYPE_ORDER = {"BANK", "CASH", "ASSET", "LIABILITY",
            "EQUITY", "INCOME", "EXPENSE"};

    private PackData pack;
    private int tab = 0;
    private String search = "";
    private boolean salesShowBills = false;
    private String pendingExportText = "";

    private FrameLayout contentBox;
    private ImageView fab;
    private final List<LinearLayout> tabItems = new ArrayList<LinearLayout>();
    private final List<ImageView> tabIcons = new ArrayList<ImageView>();
    private final List<TextView> tabLabels = new ArrayList<TextView>();
    private TextView companyTitle;
    private TextView companySubtitle;
    private TextView revisionChip;

    private LinearLayout txnListBox;
    private TextView txnSummary;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        pack = PackData.restoreSession(this);
        if (pack == null) {
            pack = new PackData();
        }
        buildLayout();
        selectTab(0);
    }

    private void buildLayout() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Ui.color(this, R.color.aera_bg));

        // Top app bar
        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.setBackgroundColor(Ui.color(this, R.color.aera_surface));
        top.setPadding(Ui.dp(this, 16), Ui.dp(this, 10), Ui.dp(this, 8), Ui.dp(this, 10));
        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        companyTitle = Ui.text(this, "Aera Mobile", 20f, R.color.aera_text, true);
        companySubtitle = Ui.text(this, "Open an Aera sync file to start", 12f, R.color.aera_muted, false);
        titles.addView(companyTitle);
        titles.addView(companySubtitle);
        top.addView(titles, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        revisionChip = Ui.text(this, "No file", 11f, R.color.aera_muted, true);
        revisionChip.setPadding(Ui.dp(this, 10), Ui.dp(this, 5), Ui.dp(this, 10), Ui.dp(this, 5));
        revisionChip.setBackground(Ui.round(this, Ui.color(this, R.color.aera_surface_alt), 20f));
        top.addView(revisionChip);

        final ImageView overflow = Ui.icon(this, R.drawable.ic_more, R.color.aera_muted, 24);
        LinearLayout.LayoutParams overflowParams = new LinearLayout.LayoutParams(
                Ui.dp(this, 48), Ui.dp(this, 48));
        overflowParams.leftMargin = Ui.dp(this, 4);
        overflow.setPadding(Ui.dp(this, 12), Ui.dp(this, 12), Ui.dp(this, 12), Ui.dp(this, 12));
        overflow.setBackground(Ui.rippleBg(this, Ui.round(this, 0x00000000, 24f)));
        overflow.setClickable(true);
        overflow.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                showMenu(overflow);
            }
        });
        top.addView(overflow, overflowParams);
        root.addView(top);
        root.addView(divider());

        // Content area with floating add button
        FrameLayout host = new FrameLayout(this);
        contentBox = new FrameLayout(this);
        host.addView(contentBox, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        fab = new ImageView(this);
        fab.setImageResource(R.drawable.ic_add);
        fab.setColorFilter(Ui.color(this, R.color.aera_on_primary));
        fab.setBackground(Ui.rippleBg(this, Ui.oval(this, Ui.color(this, R.color.aera_primary))));
        fab.setElevation(Ui.dp(this, 6));
        fab.setClickable(true);
        fab.setContentDescription("New transaction");
        FrameLayout.LayoutParams fabParams = new FrameLayout.LayoutParams(
                Ui.dp(this, 56), Ui.dp(this, 56));
        fabParams.gravity = Gravity.BOTTOM | Gravity.END;
        fabParams.setMargins(0, 0, Ui.dp(this, 18), Ui.dp(this, 18));
        fab.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                TransactionEditor.show(MainActivity.this, pack, null, new Runnable() {
                    public void run() {
                        refreshAll();
                    }
                });
            }
        });
        host.addView(fab, fabParams);
        root.addView(host, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        root.addView(divider());
        LinearLayout nav = new LinearLayout(this);
        nav.setOrientation(LinearLayout.HORIZONTAL);
        nav.setBackgroundColor(Ui.color(this, R.color.aera_surface));
        nav.setElevation(Ui.dp(this, 8));
        nav.setPadding(Ui.dp(this, 2), Ui.dp(this, 4), Ui.dp(this, 2), Ui.dp(this, 4));
        for (int i = 0; i < TAB_LABELS.length; i++) {
            final int index = i;
            LinearLayout item = new LinearLayout(this);
            item.setOrientation(LinearLayout.VERTICAL);
            item.setGravity(Gravity.CENTER);
            item.setMinimumHeight(Ui.dp(this, 58));
            item.setPadding(Ui.dp(this, 2), Ui.dp(this, 6), Ui.dp(this, 2), Ui.dp(this, 6));
            item.setClickable(true);
            item.setFocusable(true);
            ImageView icon = Ui.icon(this, TAB_ICONS[i], R.color.aera_muted, 22);
            icon.setLayoutParams(new LinearLayout.LayoutParams(Ui.dp(this, 22), Ui.dp(this, 22)));
            TextView label = Ui.text(this, TAB_LABELS[i], 9f, R.color.aera_muted, true);
            label.setGravity(Gravity.CENTER);
            label.setMaxLines(1);
            LinearLayout.LayoutParams labelParams = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            labelParams.topMargin = Ui.dp(this, 3);
            item.addView(icon);
            item.addView(label, labelParams);
            item.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    selectTab(index);
                }
            });
            LinearLayout.LayoutParams itemParams = new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            itemParams.setMargins(Ui.dp(this, 2), 0, Ui.dp(this, 2), 0);
            nav.addView(item, itemParams);
            tabItems.add(item);
            tabIcons.add(icon);
            tabLabels.add(label);
        }
        root.addView(nav, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        setContentView(root);
    }

    private View divider() {
        View view = new View(this);
        view.setBackgroundColor(Ui.color(this, R.color.aera_border));
        view.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, Ui.dp(this, 1))));
        return view;
    }

    private void showMenu(View anchor) {
        PopupMenu menu = new PopupMenu(this, anchor);
        menu.getMenu().add(0, 1, 0, "Open sync file");
        menu.getMenu().add(0, 2, 1, "Export sync file");
        menu.getMenu().add(0, 3, 2, "About Aera Mobile");
        menu.setOnMenuItemClickListener(new PopupMenu.OnMenuItemClickListener() {
            public boolean onMenuItemClick(MenuItem item) {
                if (item.getItemId() == 1) {
                    chooseFile();
                    return true;
                }
                if (item.getItemId() == 2) {
                    chooseExportFile();
                    return true;
                }
                if (item.getItemId() == 3) {
                    showAbout();
                    return true;
                }
                return false;
            }
        });
        menu.show();
    }

    private void showAbout() {
        new AlertDialog.Builder(this)
                .setTitle("Aera Mobile 1.0.0")
                .setMessage("Companion app for Aera desktop two-way sync.\n\n"
                        + "Sync format: " + PackData.FORMAT + "\n"
                        + "No internet permission. No server. Figures come only from the sync file "
                        + "you open.\n\n"
                        + "Transactions are saved on the phone and sent back in the exported sync "
                        + "file. Aera on the computer stays the only ledger.")
                .setPositiveButton("Close", null)
                .show();
    }

    // ----- Tabs and header -----

    private void selectTab(int index) {
        tab = index;
        for (int i = 0; i < tabItems.size(); i++) {
            boolean selected = i == index;
            tabItems.get(i).setBackground(selected
                    ? Ui.round(this, Ui.color(this, R.color.aera_selected_bg), 12f) : null);
            int colorRes = selected ? R.color.aera_selected_text : R.color.aera_muted;
            tabIcons.get(i).setColorFilter(Ui.color(this, colorRes));
            tabLabels.get(i).setTextColor(Ui.color(this, colorRes));
        }
        refreshAll();
    }

    private void updateHeader() {
        if (pack.isOpen()) {
            companyTitle.setText(pack.companyName);
            companySubtitle.setText(pack.accounts.size() + " accounts  ·  "
                    + pack.transactions.size() + " transactions");
        } else {
            companyTitle.setText("Aera Mobile");
            companySubtitle.setText("Open an Aera sync file to start");
        }
        int pending = pack.isOpen() ? pack.pendingChanges() : 0;
        if (!pack.isOpen()) {
            revisionChip.setText("No file");
            revisionChip.setTextColor(Ui.color(this, R.color.aera_muted));
            revisionChip.setBackground(Ui.round(this, Ui.color(this, R.color.aera_surface_alt), 20f));
        } else if (pending > 0) {
            revisionChip.setText(pending + " unsaved");
            revisionChip.setTextColor(Ui.color(this, R.color.aera_warning_text));
            revisionChip.setBackground(Ui.round(this, Ui.color(this, R.color.aera_warning_bg), 20f));
        } else {
            revisionChip.setText("Rev " + shortRevision());
            revisionChip.setTextColor(Ui.color(this, R.color.aera_selected_text));
            revisionChip.setBackground(Ui.round(this, Ui.color(this, R.color.aera_selected_bg), 20f));
        }
    }

    private String shortRevision() {
        if (openedRevisionText().isEmpty()) {
            return "—";
        }
        return openedRevisionText().length() > 8 ? openedRevisionText().substring(0, 8)
                : openedRevisionText();
    }

    private String openedRevisionText() {
        return pack.openedRevision == null ? "" : pack.openedRevision;
    }

    private void refreshAll() {
        updateHeader();
        contentBox.removeAllViews();
        txnListBox = null;
        txnSummary = null;
        fab.setVisibility(tab == 1 && pack.isOpen() ? View.VISIBLE : View.GONE);
        int bottomPad = tab == 1 && pack.isOpen() ? 88 : 24;
        View screen;
        if (!pack.isOpen()) {
            screen = buildNoFileScreen();
        } else if (tab == 0) {
            screen = buildDashboard(bottomPad);
        } else if (tab == 1) {
            screen = buildTransactions(bottomPad);
        } else if (tab == 2) {
            screen = buildAccounts(bottomPad);
        } else if (tab == 3) {
            screen = buildSales(bottomPad);
        } else if (tab == 4) {
            screen = buildPayroll(bottomPad);
        } else {
            screen = buildSync(bottomPad);
        }
        contentBox.addView(screen, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private String money(long cents) {
        return PackData.formatMoney(cents, pack.currency);
    }

    private ScrollView scrollScreen(int bottomPad) {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setClipToPadding(false);
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(Ui.dp(this, 16), Ui.dp(this, 16), Ui.dp(this, 16), Ui.dp(this, bottomPad));
        scroll.addView(body);
        return scroll;
    }

    private LinearLayout bodyOf(ScrollView scroll) {
        return (LinearLayout) scroll.getChildAt(0);
    }

    private void addHeading(LinearLayout body, String title, String subtitle) {
        body.addView(Ui.text(this, title, 24f, R.color.aera_text, true));
        TextView sub = Ui.text(this, subtitle, 13f, R.color.aera_muted, false);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = Ui.dp(this, 2);
        params.bottomMargin = Ui.dp(this, 14);
        body.addView(sub, params);
    }

    private LinearLayout addCard(LinearLayout body) {
        LinearLayout card = Ui.card(this);
        body.addView(card);
        return card;
    }

    private void addKeyValue(LinearLayout parent, String key, String value, int valueColorRes) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        TextView label = Ui.text(this, key, 13f, R.color.aera_muted, false);
        row.addView(label, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView amount = Ui.money(this, value, 13f, valueColorRes);
        amount.setGravity(Gravity.END);
        row.addView(amount);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = Ui.dp(this, 4);
        params.bottomMargin = Ui.dp(this, 4);
        parent.addView(row, params);
    }

    private void addDivider(LinearLayout parent) {
        View line = new View(this);
        line.setBackgroundColor(Ui.color(this, R.color.aera_border));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, Ui.dp(this, 1)));
        params.topMargin = Ui.dp(this, 6);
        params.bottomMargin = Ui.dp(this, 6);
        parent.addView(line, params);
    }

    // ----- No file screen -----

    private View buildNoFileScreen() {
        ScrollView scroll = scrollScreen(24);
        LinearLayout body = bodyOf(scroll);
        body.addView(Ui.emptyState(this, R.drawable.ic_sync, "No sync file open",
                "On the computer, open Aera and go to Mobile sync. Export a sync file, copy the "
                        + "JSON file to this phone, then open it here."));
        TextView open = Ui.button(this, "Open sync file", R.color.aera_primary,
                R.color.aera_on_primary, false);
        open.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                chooseFile();
            }
        });
        body.addView(open);
        LinearLayout card = addCard(body);
        TextView title = Ui.text(this, "What you can do", 15f, R.color.aera_text, true);
        card.addView(title);
        String[] lines = {"See the dashboard, accounts, invoices, bills and payroll from Aera.",
                "Add, edit and delete transactions offline.",
                "Export the sync file and import it in Aera on the computer.",
                "No internet is used. You move the file yourself."};
        for (String line : lines) {
            TextView item = Ui.text(this, "•  " + line, 13f, R.color.aera_muted, false);
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            params.topMargin = Ui.dp(this, 6);
            card.addView(item, params);
        }
        return scroll;
    }

    // ----- Dashboard -----

    private View buildDashboard(int bottomPad) {
        ScrollView scroll = scrollScreen(bottomPad);
        LinearLayout body = bodyOf(scroll);
        addHeading(body, "Dashboard", pack.companyName + "  ·  " + pack.transactions.size()
                + " transactions  ·  " + pack.accounts.size() + " accounts");

        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        row1.addView(statCard("Cash & bank", pack.cashTotal(), "Bank and cash accounts",
                R.color.aera_text), statParams(0));
        row1.addView(statCard("Net income", pack.netIncome(), "Income minus expenses",
                pack.netIncome() < 0 ? R.color.aera_danger_text : R.color.aera_accent), statParams(1));
        body.addView(row1);

        LinearLayout row2 = new LinearLayout(this);
        row2.setOrientation(LinearLayout.HORIZONTAL);
        row2.addView(statCard("Income", pack.incomeTotal(), "Income accounts",
                R.color.aera_accent), statParams(0));
        row2.addView(statCard("Expenses", pack.expenseTotal(), "Expense accounts",
                R.color.aera_text), statParams(1));
        body.addView(row2);

        // Chart card
        LinearLayout chartCard = addCard(body);
        LinearLayout chartHeader = new LinearLayout(this);
        chartHeader.setOrientation(LinearLayout.HORIZONTAL);
        chartHeader.setGravity(Gravity.CENTER_VERTICAL);
        TextView chartTitle = Ui.text(this, "Income vs expenses", 15f, R.color.aera_text, true);
        chartHeader.addView(chartTitle, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        chartHeader.addView(legendDot(R.color.aera_accent));
        chartHeader.addView(Ui.text(this, " Income", 11f, R.color.aera_muted, false));
        LinearLayout.LayoutParams legendGap = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        legendGap.leftMargin = Ui.dp(this, 6);
        TextView expenseLegend = Ui.text(this, " Expenses", 11f, R.color.aera_muted, false);
        chartHeader.addView(legendDot(R.color.aera_primary), legendGap);
        chartHeader.addView(expenseLegend);
        chartCard.addView(chartHeader);
        ChartView chart = new ChartView(this);
        chart.setPoints(pack.monthly(6));
        LinearLayout.LayoutParams chartParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 180));
        chartParams.topMargin = Ui.dp(this, 10);
        chartCard.addView(chart, chartParams);
        TextView chartNote = Ui.text(this, "Last 6 months with activity.", 11f,
                R.color.aera_muted, false);
        LinearLayout.LayoutParams noteParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        noteParams.topMargin = Ui.dp(this, 6);
        chartCard.addView(chartNote, noteParams);

        // Recent transactions card
        LinearLayout recentCard = addCard(body);
        recentCard.addView(Ui.text(this, "Recent transactions", 15f, R.color.aera_text, true));
        if (pack.transactions.isEmpty()) {
            TextView none = Ui.text(this, "No transactions yet. Add one from the Transactions tab.",
                    13f, R.color.aera_muted, false);
            LinearLayout.LayoutParams noneParams = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            noneParams.topMargin = Ui.dp(this, 8);
            recentCard.addView(none, noneParams);
        } else {
            int limit = Math.min(5, pack.transactions.size());
            for (int i = 0; i < limit; i++) {
                final PackData.Txn txn = pack.transactions.get(i);
                if (i > 0) {
                    addDivider(recentCard);
                }
                LinearLayout row = new LinearLayout(this);
                row.setOrientation(LinearLayout.HORIZONTAL);
                row.setGravity(Gravity.CENTER_VERTICAL);
                row.setPadding(0, Ui.dp(this, 6), 0, Ui.dp(this, 6));
                row.setClickable(true);
                row.setOnClickListener(new View.OnClickListener() {
                    public void onClick(View v) {
                        TransactionEditor.show(MainActivity.this, pack, txn.id, new Runnable() {
                            public void run() {
                                refreshAll();
                            }
                        });
                    }
                });
                LinearLayout middle = new LinearLayout(this);
                middle.setOrientation(LinearLayout.VERTICAL);
                String description = txn.description.isEmpty() ? "(no description)" : txn.description;
                middle.addView(Ui.text(this, description, 14f, R.color.aera_text, true));
                middle.addView(Ui.text(this, shortDate(txn.date) + "  ·  " + accountSummary(txn),
                        12f, R.color.aera_muted, false));
                row.addView(middle, new LinearLayout.LayoutParams(0,
                        ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
                row.addView(Ui.money(this, money(txn.totalCents), 14f, R.color.aera_text));
                recentCard.addView(row);
            }
        }

        // Sync card
        LinearLayout syncCard = addCard(body);
        syncCard.addView(Ui.text(this, "Sync status", 15f, R.color.aera_text, true));
        TextView syncLine = Ui.text(this, "Revision " + shortRevision() + "  ·  "
                + pack.pendingChanges() + " unsaved change(s)\n"
                + pack.invoices.size() + " invoice(s)  ·  " + pack.bills.size() + " bill(s)  ·  "
                + pack.payroll.size() + " payroll run(s)", 13f, R.color.aera_muted, false);
        LinearLayout.LayoutParams syncParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        syncParams.topMargin = Ui.dp(this, 6);
        syncParams.bottomMargin = Ui.dp(this, 10);
        syncCard.addView(syncLine, syncParams);
        TextView syncButton = Ui.button(this, "Open sync and export", R.color.aera_primary,
                R.color.aera_primary, true);
        syncButton.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                selectTab(5);
            }
        });
        syncCard.addView(syncButton);
        return scroll;
    }

    private LinearLayout.LayoutParams statParams(int column) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.MATCH_PARENT, 1f);
        params.setMargins(0, 0, column == 0 ? Ui.dp(this, 12) : 0, 0);
        return params;
    }

    private LinearLayout statCard(String label, long cents, String caption, int valueColorRes) {
        LinearLayout card = Ui.card(this);
        card.setPadding(Ui.dp(this, 14), Ui.dp(this, 12), Ui.dp(this, 14), Ui.dp(this, 12));
        card.addView(Ui.text(this, label, 12f, R.color.aera_muted, true));
        TextView value = Ui.money(this, money(cents), 19f, valueColorRes);
        LinearLayout.LayoutParams valueParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        valueParams.topMargin = Ui.dp(this, 4);
        valueParams.bottomMargin = Ui.dp(this, 2);
        card.addView(value, valueParams);
        card.addView(Ui.text(this, caption, 11f, R.color.aera_muted, false));
        return card;
    }

    private View legendDot(int colorRes) {
        View dot = new View(this);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                Ui.dp(this, 8), Ui.dp(this, 8));
        dot.setLayoutParams(params);
        dot.setBackground(Ui.oval(this, Ui.color(this, colorRes)));
        return dot;
    }

    // ----- Transactions -----

    private View buildTransactions(int bottomPad) {
        ScrollView scroll = scrollScreen(bottomPad);
        LinearLayout body = bodyOf(scroll);
        addHeading(body, "Transactions", pack.transactions.size()
                + " saved transaction(s). Tap to edit, long-press to delete.");

        final EditText searchField = new EditText(this);
        searchField.setHint("Search description, account, date or amount");
        searchField.setSingleLine(true);
        searchField.setTextSize(14f);
        searchField.setText(search);
        searchField.setSelection(searchField.getText().length());
        searchField.setTextColor(Ui.color(this, R.color.aera_text));
        searchField.setHintTextColor(Ui.color(this, R.color.aera_muted));
        searchField.setBackground(Ui.roundStroke(this, Ui.color(this, R.color.aera_surface),
                10f, Ui.color(this, R.color.aera_border), 1f));
        searchField.setPadding(Ui.dp(this, 12), Ui.dp(this, 10), Ui.dp(this, 12), Ui.dp(this, 10));
        searchField.setMinHeight(Ui.dp(this, 48));
        Drawable searchIcon = getResources().getDrawable(R.drawable.ic_search, getTheme()).mutate();
        searchIcon.setTint(Ui.color(this, R.color.aera_muted));
        searchField.setCompoundDrawablesRelativeWithIntrinsicBounds(searchIcon, null, null, null);
        searchField.setCompoundDrawablePadding(Ui.dp(this, 8));
        LinearLayout.LayoutParams searchParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        searchParams.bottomMargin = Ui.dp(this, 10);
        body.addView(searchField, searchParams);
        searchField.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            public void afterTextChanged(Editable s) {
                search = s.toString();
                renderTransactions();
            }
        });

        txnSummary = Ui.text(this, "", 12f, R.color.aera_muted, true);
        LinearLayout.LayoutParams summaryParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        summaryParams.bottomMargin = Ui.dp(this, 8);
        body.addView(txnSummary, summaryParams);

        txnListBox = new LinearLayout(this);
        txnListBox.setOrientation(LinearLayout.VERTICAL);
        body.addView(txnListBox);
        renderTransactions();
        return scroll;
    }

    private List<PackData.Txn> filteredTransactions() {
        String query = search == null ? "" : search.trim().toLowerCase(Locale.US);
        List<PackData.Txn> result = new ArrayList<PackData.Txn>();
        for (PackData.Txn txn : pack.transactions) {
            if (query.isEmpty() || matches(txn, query)) {
                result.add(txn);
            }
        }
        return result;
    }

    private boolean matches(PackData.Txn txn, String query) {
        StringBuilder haystack = new StringBuilder();
        haystack.append(txn.description).append(' ').append(txn.number).append(' ')
                .append(txn.date).append(' ').append(money(txn.totalCents)).append(' ');
        for (PackData.Split split : txn.splits) {
            haystack.append(pack.accountName(split.accountId)).append(' ');
        }
        return haystack.toString().toLowerCase(Locale.US).contains(query);
    }

    private void renderTransactions() {
        if (txnListBox == null) {
            return;
        }
        txnListBox.removeAllViews();
        List<PackData.Txn> filtered = filteredTransactions();
        if (txnSummary != null) {
            if (filtered.size() == pack.transactions.size()) {
                txnSummary.setText(filtered.size() + " transaction(s)");
            } else {
                txnSummary.setText(filtered.size() + " of " + pack.transactions.size()
                        + " transaction(s)");
            }
        }
        if (filtered.isEmpty()) {
            if (pack.transactions.isEmpty()) {
                txnListBox.addView(Ui.emptyState(this, R.drawable.ic_transactions,
                        "No transactions yet", "Tap the + button to add a transaction with two or "
                                + "more balanced splits."));
            } else {
                txnListBox.addView(Ui.emptyState(this, R.drawable.ic_search, "No matches",
                        "Try another description, account, date or amount."));
            }
            return;
        }
        for (final PackData.Txn txn : filtered) {
            LinearLayout card = Ui.card(this);
            card.setOrientation(LinearLayout.HORIZONTAL);
            card.setGravity(Gravity.CENTER_VERTICAL);
            card.setPadding(Ui.dp(this, 14), Ui.dp(this, 12), Ui.dp(this, 14), Ui.dp(this, 12));
            card.setClickable(true);
            card.setBackground(Ui.rippleBg(this, Ui.roundStroke(this,
                    Ui.color(this, R.color.aera_surface), 12f,
                    Ui.color(this, R.color.aera_border), 1f)));
            card.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    TransactionEditor.show(MainActivity.this, pack, txn.id, new Runnable() {
                        public void run() {
                            refreshAll();
                        }
                    });
                }
            });
            card.setOnLongClickListener(new View.OnLongClickListener() {
                public boolean onLongClick(View v) {
                    confirmDelete(txn.id);
                    return true;
                }
            });

            LinearLayout dateBox = new LinearLayout(this);
            dateBox.setOrientation(LinearLayout.VERTICAL);
            dateBox.setGravity(Gravity.CENTER);
            dateBox.setMinimumWidth(Ui.dp(this, 44));
            String[] dateParts = dateParts(txn.date);
            dateBox.addView(Ui.text(this, dateParts[0], 10f, R.color.aera_muted, true));
            TextView day = Ui.text(this, dateParts[1], 18f, R.color.aera_text, true);
            day.setGravity(Gravity.CENTER);
            dateBox.addView(day);
            card.addView(dateBox, new LinearLayout.LayoutParams(
                    Ui.dp(this, 44), ViewGroup.LayoutParams.WRAP_CONTENT));

            LinearLayout middle = new LinearLayout(this);
            middle.setOrientation(LinearLayout.VERTICAL);
            String description = txn.description.isEmpty() ? "(no description)" : txn.description;
            middle.addView(Ui.text(this, description, 15f, R.color.aera_text, true));
            String details = accountSummary(txn);
            if (!txn.number.isEmpty()) {
                details = "#" + txn.number + "  ·  " + details;
            }
            TextView detailView = Ui.text(this, details, 12f, R.color.aera_muted, false);
            detailView.setMaxLines(2);
            middle.addView(detailView);
            LinearLayout.LayoutParams middleParams = new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            middleParams.leftMargin = Ui.dp(this, 10);
            middleParams.rightMargin = Ui.dp(this, 8);
            card.addView(middle, middleParams);

            LinearLayout right = new LinearLayout(this);
            right.setOrientation(LinearLayout.VERTICAL);
            right.setGravity(Gravity.END);
            TextView amount = Ui.money(this, money(txn.totalCents), 15f, R.color.aera_text);
            amount.setGravity(Gravity.END);
            right.addView(amount);
            TextView splits = Ui.text(this, txn.splits.size() + " split(s)", 11f,
                    R.color.aera_muted, false);
            splits.setGravity(Gravity.END);
            right.addView(splits);
            card.addView(right);
            txnListBox.addView(card);
        }
    }

    private String[] dateParts(String date) {
        String[] result = {"", "?"};
        if (date != null && date.matches("^\\d{4}-\\d{2}-\\d{2}$")) {
            try {
                String[] parts = date.split("-");
                int month = Integer.parseInt(parts[1]);
                String[] names = {"JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP",
                        "OCT", "NOV", "DEC"};
                result[0] = names[Math.max(0, Math.min(11, month - 1))];
                result[1] = parts[2];
            } catch (Exception ignored) {
                // Keep the fallback labels.
            }
        }
        return result;
    }

    private String shortDate(String date) {
        String[] parts = dateParts(date);
        return parts[0].isEmpty() ? date : parts[0] + " " + parts[1];
    }

    private String accountSummary(PackData.Txn txn) {
        StringBuilder builder = new StringBuilder();
        for (PackData.Split split : txn.splits) {
            if (builder.length() > 0) {
                builder.append("  ·  ");
            }
            builder.append(pack.accountName(split.accountId));
        }
        return builder.toString();
    }

    private void confirmDelete(final String id) {
        new AlertDialog.Builder(this)
                .setTitle("Delete transaction?")
                .setMessage("This removes the transaction on the phone. Aera refuses the import "
                        + "if the same transaction also changed on the computer.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Delete", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        try {
                            pack.delete(id);
                            pack.saveSession(MainActivity.this);
                        } catch (Exception error) {
                            showError("Could not delete the transaction: " + error.getMessage());
                            return;
                        }
                        refreshAll();
                        Toast.makeText(MainActivity.this, "Deleted on the phone. Export the sync "
                                + "file to send it to Aera.", Toast.LENGTH_LONG).show();
                    }
                })
                .show();
    }

    // ----- Accounts -----

    private View buildAccounts(int bottomPad) {
        ScrollView scroll = scrollScreen(bottomPad);
        LinearLayout body = bodyOf(scroll);
        addHeading(body, "Accounts", "Balances from all transactions. Ledger sign: debit positive, "
                + "credit negative.");
        Map<String, Long> balances = pack.accountBalances();

        // Summary card
        LinearLayout summary = addCard(body);
        addKeyValue(summary, "Cash & bank", money(pack.cashTotal()), R.color.aera_text);
        addKeyValue(summary, "Income", money(pack.incomeTotal()), R.color.aera_accent);
        addKeyValue(summary, "Expenses", money(pack.expenseTotal()), R.color.aera_text);
        addKeyValue(summary, "Net income", money(pack.netIncome()),
                pack.netIncome() < 0 ? R.color.aera_danger_text : R.color.aera_accent);

        if (pack.accounts.isEmpty()) {
            body.addView(Ui.emptyState(this, R.drawable.ic_accounts, "No accounts",
                    "Accounts come from the Aera sync file."));
            return scroll;
        }
        Map<String, List<PackData.Account>> groups = new LinkedHashMap<String, List<PackData.Account>>();
        for (String type : ACCOUNT_TYPE_ORDER) {
            groups.put(type, new ArrayList<PackData.Account>());
        }
        List<PackData.Account> other = new ArrayList<PackData.Account>();
        for (PackData.Account account : pack.accounts) {
            if ("ROOT".equals(account.type)) {
                continue;
            }
            List<PackData.Account> list = groups.get(account.type);
            if (list != null) {
                list.add(account);
            } else {
                other.add(account);
            }
        }
        groups.put("OTHER", other);
        for (Map.Entry<String, List<PackData.Account>> entry : groups.entrySet()) {
            List<PackData.Account> list = entry.getValue();
            if (list.isEmpty()) {
                continue;
            }
            long subtotal = 0;
            for (PackData.Account account : list) {
                Long value = balances.get(account.id);
                subtotal += value == null ? 0L : value;
            }
            LinearLayout header = new LinearLayout(this);
            header.setOrientation(LinearLayout.HORIZONTAL);
            header.setGravity(Gravity.CENTER_VERTICAL);
            String label = typeLabel(entry.getKey()) + "  (" + list.size() + ")";
            header.addView(Ui.text(this, label, 14f, R.color.aera_text, true),
                    new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            TextView total = Ui.money(this, money(subtotal), 13f, R.color.aera_muted);
            header.addView(total);
            LinearLayout.LayoutParams headerParams = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            headerParams.topMargin = Ui.dp(this, 6);
            headerParams.bottomMargin = Ui.dp(this, 8);
            body.addView(header, headerParams);

            LinearLayout groupCard = addCard(body);
            groupCard.setPadding(Ui.dp(this, 14), Ui.dp(this, 4), Ui.dp(this, 14), Ui.dp(this, 4));
            for (int i = 0; i < list.size(); i++) {
                PackData.Account account = list.get(i);
                if (i > 0) {
                    addDivider(groupCard);
                }
                LinearLayout row = new LinearLayout(this);
                row.setOrientation(LinearLayout.HORIZONTAL);
                row.setGravity(Gravity.CENTER_VERTICAL);
                row.setPadding(0, Ui.dp(this, 9), 0, Ui.dp(this, 9));
                LinearLayout names = new LinearLayout(this);
                names.setOrientation(LinearLayout.VERTICAL);
                names.addView(Ui.text(this, account.name, 14f, R.color.aera_text, true));
                String sub = account.type + (account.placeholder ? "  ·  placeholder" : "");
                names.addView(Ui.text(this, sub, 11f, R.color.aera_muted, false));
                row.addView(names, new LinearLayout.LayoutParams(0,
                        ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
                Long value = balances.get(account.id);
                long cents = value == null ? 0L : value;
                TextView balance = Ui.money(this, money(cents), 14f,
                        cents < 0 ? R.color.aera_danger_text : R.color.aera_text);
                row.addView(balance);
                groupCard.addView(row);
            }
        }
        return scroll;
    }

    private String typeLabel(String type) {
        if ("BANK".equals(type)) {
            return "Bank";
        }
        if ("CASH".equals(type)) {
            return "Cash";
        }
        if ("ASSET".equals(type)) {
            return "Assets";
        }
        if ("LIABILITY".equals(type)) {
            return "Liabilities";
        }
        if ("EQUITY".equals(type)) {
            return "Equity";
        }
        if ("INCOME".equals(type)) {
            return "Income";
        }
        if ("EXPENSE".equals(type)) {
            return "Expenses";
        }
        return "Other";
    }

    // ----- Sales (invoices and bills) -----

    private View buildSales(int bottomPad) {
        ScrollView scroll = scrollScreen(bottomPad);
        LinearLayout body = bodyOf(scroll);
        addHeading(body, "Sales", "Customer invoices and vendor bills. Read-only on the phone.");

        LinearLayout toggle = new LinearLayout(this);
        toggle.setOrientation(LinearLayout.HORIZONTAL);
        toggle.setBackground(Ui.round(this, Ui.color(this, R.color.aera_surface_alt), 10f));
        toggle.setPadding(Ui.dp(this, 4), Ui.dp(this, 4), Ui.dp(this, 4), Ui.dp(this, 4));
        TextView invoicesTab = segment("Invoices  (" + pack.invoices.size() + ")", !salesShowBills);
        TextView billsTab = segment("Bills  (" + pack.bills.size() + ")", salesShowBills);
        invoicesTab.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                salesShowBills = false;
                refreshAll();
            }
        });
        billsTab.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                salesShowBills = true;
                refreshAll();
            }
        });
        toggle.addView(invoicesTab, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        toggle.addView(billsTab, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        LinearLayout.LayoutParams toggleParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        toggleParams.bottomMargin = Ui.dp(this, 12);
        body.addView(toggle, toggleParams);

        List<PackData.Invoice> items = salesShowBills ? pack.bills : pack.invoices;
        long openBalance = 0;
        int openCount = 0;
        for (PackData.Invoice item : items) {
            if (item.balanceCents != 0) {
                openBalance += item.balanceCents;
                openCount++;
            }
        }
        TextView summary = Ui.text(this, items.size() + " " + (salesShowBills ? "bill(s)" : "invoice(s)")
                + "  ·  " + openCount + " with a balance  ·  " + money(openBalance),
                12f, R.color.aera_muted, true);
        LinearLayout.LayoutParams summaryParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        summaryParams.bottomMargin = Ui.dp(this, 8);
        body.addView(summary, summaryParams);

        if (items.isEmpty()) {
            if (salesShowBills) {
                body.addView(Ui.emptyState(this, R.drawable.ic_sales, "No bills in this sync file",
                        "Bills saved in Aera appear here after the next sync file export."));
            } else {
                body.addView(Ui.emptyState(this, R.drawable.ic_sales, "No invoices in this sync file",
                        "Invoices saved in Aera appear here after the next sync file export."));
            }
            return scroll;
        }
        for (PackData.Invoice item : items) {
            LinearLayout card = addCard(body);
            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);
            String party = item.partyName.isEmpty() ? "Unknown party" : item.partyName;
            top.addView(Ui.text(this, party, 15f, R.color.aera_text, true),
                    new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            top.addView(statusPill(item.status));
            card.addView(top);

            StringBuilder meta = new StringBuilder();
            if (!item.number.isEmpty()) {
                meta.append("#").append(item.number);
            }
            if (!item.date.isEmpty()) {
                if (meta.length() > 0) {
                    meta.append("  ·  ");
                }
                meta.append(shortDate(item.date));
            }
            if (!item.dueDate.isEmpty()) {
                if (meta.length() > 0) {
                    meta.append("  ·  ");
                }
                meta.append("Due ").append(shortDate(item.dueDate));
            }
            if (meta.length() > 0) {
                TextView metaView = Ui.text(this, meta.toString(), 12f, R.color.aera_muted, false);
                LinearLayout.LayoutParams metaParams = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                metaParams.topMargin = Ui.dp(this, 4);
                card.addView(metaView, metaParams);
            }

            LinearLayout footer = new LinearLayout(this);
            footer.setOrientation(LinearLayout.HORIZONTAL);
            footer.setGravity(Gravity.CENTER_VERTICAL);
            LinearLayout.LayoutParams footerParams = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            footerParams.topMargin = Ui.dp(this, 10);
            footer.addView(Ui.text(this, "Total  " + money(item.totalCents), 12f,
                    R.color.aera_muted, false),
                    new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            TextView balance = Ui.money(this, "Balance  " + money(item.balanceCents), 14f,
                    item.balanceCents > 0 ? R.color.aera_text : R.color.aera_success_text);
            footer.addView(balance);
            card.addView(footer, footerParams);
        }
        return scroll;
    }

    private TextView segment(String label, boolean selected) {
        TextView view = Ui.text(this, label, 13f, selected ? R.color.aera_on_primary
                : R.color.aera_muted, true);
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(Ui.dp(this, 44));
        view.setClickable(true);
        view.setBackground(Ui.rippleBg(this, selected
                ? Ui.round(this, Ui.color(this, R.color.aera_primary), 8f)
                : Ui.round(this, 0x00000000, 8f)));
        return view;
    }

    private TextView statusPill(String status) {
        String clean = status == null ? "" : status.trim();
        String lower = clean.toLowerCase(Locale.US);
        int bg = R.color.aera_surface_alt;
        int text = R.color.aera_muted;
        if (lower.contains("paid")) {
            bg = R.color.aera_success_bg;
            text = R.color.aera_success_text;
        } else if (lower.contains("overdue")) {
            bg = R.color.aera_danger_bg;
            text = R.color.aera_danger_text;
        } else if (lower.contains("partial") || lower.contains("part")) {
            bg = R.color.aera_warning_bg;
            text = R.color.aera_warning_text;
        } else if (lower.contains("open")) {
            bg = R.color.aera_selected_bg;
            text = R.color.aera_selected_text;
        }
        String label = clean.isEmpty() ? "Unknown" : clean.toUpperCase(Locale.US);
        return Ui.pill(this, label, bg, text);
    }

    // ----- Payroll -----

    private View buildPayroll(int bottomPad) {
        ScrollView scroll = scrollScreen(bottomPad);
        LinearLayout body = bodyOf(scroll);
        addHeading(body, "Payroll", "Saved pay runs from the Aera sync file.");

        LinearLayout note = new LinearLayout(this);
        note.setBackground(Ui.round(this, Ui.color(this, R.color.aera_warning_bg), 10f));
        note.setPadding(Ui.dp(this, 14), Ui.dp(this, 10), Ui.dp(this, 14), Ui.dp(this, 10));
        note.addView(Ui.text(this, "Payroll is read-only on the phone. Change pay runs in Aera on "
                + "the computer.", 13f, R.color.aera_warning_text, true));
        LinearLayout.LayoutParams noteParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        noteParams.bottomMargin = Ui.dp(this, 12);
        body.addView(note, noteParams);

        if (pack.payroll.isEmpty()) {
            body.addView(Ui.emptyState(this, R.drawable.ic_payroll, "No payroll runs",
                    "Saved pay runs appear here after the next sync file export from Aera."));
            return scroll;
        }
        for (PackData.PayrollRun run : pack.payroll) {
            LinearLayout card = addCard(body);
            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);
            String period = run.periodEnd.isEmpty() ? "Pay run" : "Pay period ending "
                    + shortDate(run.periodEnd);
            top.addView(Ui.text(this, period, 15f, R.color.aera_text, true),
                    new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            if (!run.year.isEmpty()) {
                top.addView(Ui.pill(this, run.year, R.color.aera_selected_bg,
                        R.color.aera_selected_text));
            }
            card.addView(top);
            TextView count = Ui.text(this, run.employeeCount + " employee(s)", 12f,
                    R.color.aera_muted, false);
            LinearLayout.LayoutParams countParams = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            countParams.topMargin = Ui.dp(this, 2);
            countParams.bottomMargin = Ui.dp(this, 6);
            card.addView(count, countParams);
            addKeyValue(card, "Gross pay", money(run.grossCents), R.color.aera_text);
            addKeyValue(card, "Net pay", money(run.netCents), R.color.aera_accent);
            addKeyValue(card, "Employee taxes", money(run.employeeTaxesCents), R.color.aera_text);
            addKeyValue(card, "Employer taxes", money(run.employerTaxesCents), R.color.aera_text);
        }
        return scroll;
    }

    // ----- Sync -----

    private View buildSync(int bottomPad) {
        ScrollView scroll = scrollScreen(bottomPad);
        LinearLayout body = bodyOf(scroll);
        addHeading(body, "Sync", "Two-way sync with Aera on the computer using one JSON file.");

        LinearLayout status = addCard(body);
        status.addView(Ui.text(this, "Sync file", 15f, R.color.aera_text, true));
        LinearLayout.LayoutParams firstParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        firstParams.bottomMargin = Ui.dp(this, 6);
        addKeyValue(status, "Company", pack.companyName, R.color.aera_text);
        addKeyValue(status, "Revision", shortRevision(), R.color.aera_text);
        addKeyValue(status, "Opened revision", openedRevisionText().isEmpty() ? "—"
                : openedRevisionText(), R.color.aera_text);
        addKeyValue(status, "Accounts", String.valueOf(pack.accounts.size()), R.color.aera_text);
        addKeyValue(status, "Transactions", String.valueOf(pack.transactions.size()),
                R.color.aera_text);
        int added = pack.pendingAdded();
        int edited = pack.pendingEdited();
        int deleted = pack.pendingDeleted();
        String pendingText = pack.pendingChanges() == 0 ? "None" : pack.pendingChanges()
                + " (" + added + " added, " + edited + " edited, " + deleted + " deleted)";
        addKeyValue(status, "Changes to send", pendingText,
                pack.pendingChanges() > 0 ? R.color.aera_warning_text : R.color.aera_success_text);
        addKeyValue(status, "Saved on phone", pack.lastSavedText.isEmpty() ? "not yet"
                : pack.lastSavedText, R.color.aera_muted);
        addKeyValue(status, "Last export", pack.lastExportedText.isEmpty() ? "not yet"
                : pack.lastExportedText, R.color.aera_muted);

        TextView open = Ui.button(this, "Open sync file", R.color.aera_primary,
                R.color.aera_on_primary, false);
        LinearLayout.LayoutParams openParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        openParams.bottomMargin = Ui.dp(this, 10);
        body.addView(open, openParams);
        open.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                chooseFile();
            }
        });

        TextView export = Ui.button(this, "Export sync file", R.color.aera_accent,
                R.color.aera_accent, true);
        LinearLayout.LayoutParams exportParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        exportParams.bottomMargin = Ui.dp(this, 16);
        body.addView(export, exportParams);
        export.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                chooseExportFile();
            }
        });

        LinearLayout how = addCard(body);
        how.addView(Ui.text(this, "How two-way sync works", 15f, R.color.aera_text, true));
        String[] steps = {
                "1.  On the computer, open Aera and go to Mobile sync. Export the sync file.",
                "2.  Copy the JSON file to the phone and open it here.",
                "3.  Add, edit or delete transactions. Each save is kept on the phone.",
                "4.  Export the sync file and import it in Aera on the computer."};
        for (String step : steps) {
            TextView item = Ui.text(this, step, 13f, R.color.aera_muted, false);
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            params.topMargin = Ui.dp(this, 8);
            how.addView(item, params);
        }

        LinearLayout conflict = new LinearLayout(this);
        conflict.setOrientation(LinearLayout.VERTICAL);
        conflict.setBackground(Ui.round(this, Ui.color(this, R.color.aera_warning_bg), 10f));
        conflict.setPadding(Ui.dp(this, 14), Ui.dp(this, 12), Ui.dp(this, 14), Ui.dp(this, 12));
        conflict.addView(Ui.text(this, "Conflicts", 13f, R.color.aera_warning_text, true));
        TextView conflictText = Ui.text(this, "If the same transaction changed on the computer and "
                + "on the phone, Aera refuses the whole import and names the transaction. Nothing is "
                + "changed. Export a fresh sync file and try again.", 13f,
                R.color.aera_warning_text, false);
        LinearLayout.LayoutParams conflictTextParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        conflictTextParams.topMargin = Ui.dp(this, 4);
        conflict.addView(conflictText, conflictTextParams);
        LinearLayout.LayoutParams conflictParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        conflictParams.bottomMargin = Ui.dp(this, 12);
        body.addView(conflict, conflictParams);

        LinearLayout offline = addCard(body);
        offline.addView(Ui.text(this, "Works offline", 15f, R.color.aera_text, true));
        TextView offlineText = Ui.text(this, "Aera Mobile has no internet permission and no server. "
                + "Invoices, bills, payroll and accounts are read-only here; change them in Aera on "
                + "the computer.", 13f, R.color.aera_muted, false);
        LinearLayout.LayoutParams offlineParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        offlineParams.topMargin = Ui.dp(this, 6);
        offline.addView(offlineText, offlineParams);
        return scroll;
    }

    // ----- File open and export -----

    private void chooseFile() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"application/json", "text/plain"});
        startActivityForResult(intent, REQ_OPEN);
    }

    private void chooseExportFile() {
        if (!pack.isOpen()) {
            showError("Open a sync file first.");
            return;
        }
        try {
            JSONObject out = pack.exportObject();
            pendingExportText = out.toString(2);
        } catch (Exception error) {
            showError("Could not prepare the sync file: " + error.getMessage());
            return;
        }
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("application/json");
        intent.putExtra(Intent.EXTRA_TITLE, "aera-mobile-" + PackData.fileStamp() + ".json");
        startActivityForResult(intent, REQ_SAVE);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        Uri uri = data.getData();
        if (requestCode == REQ_OPEN) {
            loadPack(uri);
        } else if (requestCode == REQ_SAVE) {
            writeExport(uri);
        }
    }

    private void loadPack(Uri uri) {
        try {
            String text = PackData.readStream(getContentResolver().openInputStream(uri));
            pack.openText(text);
            pack.saveSession(this);
        } catch (Exception error) {
            showError("Could not open the sync file: " + error.getMessage());
            return;
        }
        search = "";
        salesShowBills = false;
        selectTab(0);
        Toast.makeText(this, "Opened " + pack.companyName + " with " + pack.transactions.size()
                + " transaction(s).", Toast.LENGTH_LONG).show();
    }

    private void writeExport(Uri uri) {
        if (pendingExportText.isEmpty()) {
            return;
        }
        try {
            OutputStream stream = getContentResolver().openOutputStream(uri, "wt");
            if (stream == null) {
                throw new IllegalStateException("The chosen location could not be opened for writing.");
            }
            try {
                stream.write(pendingExportText.getBytes(StandardCharsets.UTF_8));
                stream.flush();
            } finally {
                stream.close();
            }
            pendingExportText = "";
            pack.lastExportedText = PackData.nowLocal();
            pack.saveSession(this);
            refreshAll();
            Toast.makeText(this, "Sync file saved. Copy it to the computer and import it in Aera.",
                    Toast.LENGTH_LONG).show();
        } catch (Exception error) {
            showError("Could not save the sync file: " + error.getMessage());
        }
    }

    private void showError(String message) {
        new AlertDialog.Builder(this)
                .setTitle("Aera Mobile")
                .setMessage(message)
                .setPositiveButton("OK", null)
                .show();
    }
}
