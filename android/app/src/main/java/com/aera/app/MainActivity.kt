package com.aera.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * Aera Android client.
 *
 * Reads and writes the same `.aera` company files through the Aera web service (src/aera/web.py).
 * The server address is entered at run time; no address, password or token is stored on the device.
 * Every write call is authorised and permission-checked by the server, which is the single writer.
 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { MaterialTheme { AeraApp() } }
    }
}

private val PANELS = listOf(
    "Dashboard" to "dashboard", "Accounts" to "accounts", "Journal" to "journal",
    "Banking" to "banking", "Parties" to "parties", "Documents" to "documents",
    "Reports" to "reports", "Payroll" to "payroll", "Budgets" to "budgets",
    "Taxes" to "taxes", "Attachments" to "attachments", "Assets" to "assets",
    "Loans" to "loans", "Backups" to "backups", "AI" to "ai", "Benchmarks" to "benchmarks",
    "Taxora" to "taxora", "Users" to "users",
)

@Composable
fun AeraApp() {
    val scope = rememberCoroutineScope()
    val api = remember { ApiClient("http://10.0.2.2:8000") }
    var server by remember { mutableStateOf("http://10.0.2.2:8000") }
    var folder by remember { mutableStateOf(".") }
    var companies by remember { mutableStateOf(listOf<CompanyInfo>()) }
    var companyPath by remember { mutableStateOf("") }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var status by remember { mutableStateOf("Set the server address and load companies.") }
    var signedIn by remember { mutableStateOf(false) }
    var panel by remember { mutableStateOf("dashboard") }
    var output by remember { mutableStateOf("") }

    fun run(block: suspend () -> Unit) {
        scope.launch {
            status = try {
                withContext(Dispatchers.IO) { block() }
                ""
            } catch (error: Exception) {
                "Error: ${error.message}"
            }
        }
    }

    fun loadPanel(name: String) {
        panel = name
        output = ""
        run {
            api.server = server
            output = when (name) {
                "dashboard" -> api.dashboard() + "\nTasks: " + api.tasks() + "\nReconciliation: " + api.reconciliation()
                "accounts" -> api.accounts().let { (names, types) ->
                    names.entries.joinToString("\n") { (id, label) -> "$label  [${types[id] ?: ""}]" }.ifBlank { "No accounts." }
                }
                "journal" -> api.postings().joinToString("\n") { "${it.date}  ${it.description}  ${it.splits}" }.ifBlank { "No saved postings." }
                "reports" -> api.report("profit_and_loss", "2026-01-01", "2026-12-31")
                "assets" -> api.assets().joinToString("\n") { "${it.id}: ${it.description} (${it.cost})" }.ifBlank { "No saved fixed assets." }
                "loans" -> api.loans().joinToString("\n") { "${it.id}: ${it.name} ${it.principal} @ ${it.rate} x ${it.periods}" }.ifBlank { "No saved loans." }
                "banking" -> api.banking().let { state ->
                    val header = if (state.bankAccountId.isEmpty()) "No bank account chosen." else "Bank account: ${state.bankAccountId}"
                    val warning = if (state.watchText.isEmpty()) "" else "\nWarning: ${state.watchText}"
                    header + warning + "\n" + state.lines.joinToString("\n") { "${it.date}  ${it.description}  ${it.amount}  ${it.status}" }.ifBlank { "No bank lines saved." }
                }
                "parties" -> api.parties().joinToString("\n") { "${it.id}: ${it.kind} ${it.name}" }.ifBlank { "No parties." }
                "documents" -> api.documents().joinToString("\n") { "${it.id}: ${it.kind} ${it.total} (balance ${it.balance}) ${it.postedOn}" }.ifBlank { "No invoices or bills." }
                "budgets" -> api.budgets()
                "attachments" -> api.attachments().joinToString("\n") { "${it.transactionId}  ${it.fileName}  ${it.size} bytes  ${it.sha256.take(12)}" }.ifBlank { "No attachments saved in the company file." }
                "backups" -> api.backups()
                "payroll" -> api.payrollRuns().joinToString("\n") { "${it.runId}  ${it.payDate}  ${it.status}  approver=${it.approver}  ${it.journalStatus}" }.ifBlank { "No pay runs." } +
                    "\nRoles: " + api.payrollRoles().joinToString("; ") { "${it.key}=${it.accountName.ifBlank { it.status }}" }
                "taxes" -> "Use the Taxes panel below. Estimate only, not for filing."
                "ai" -> "Use the AI panel below. Proposals only; nothing is posted."
                "benchmarks" -> api.benchmarkList().joinToString("\n") { "${it.metric} = ${it.value} ${it.unit} (${it.source}, ${it.asOf})" }.ifBlank { "No benchmarks saved." }
                "taxora" -> api.taxora()
                "users" -> api.users().joinToString("\n") { "${it.username} (${it.role})${if (it.active) "" else " inactive"}" }.ifBlank { "No users." }
                else -> ""
            }
        }
    }

    Column(modifier = Modifier.fillMaxSize().padding(16.dp).verticalScroll(rememberScrollState())) {
        Text("Aera", style = MaterialTheme.typography.headlineMedium)
        if (!signedIn) {
            OutlinedTextField(value = server, onValueChange = { server = it }, label = { Text("Server") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = folder, onValueChange = { folder = it }, label = { Text("Company folder") }, modifier = Modifier.fillMaxWidth())
            Button(onClick = {
                run {
                    api.server = server
                    companies = api.companies(folder)
                    if (companies.isNotEmpty()) companyPath = companies.first().path
                    status = "Loaded ${companies.size} compan${if (companies.size == 1) "y" else "ies"}."
                }
            }) { Text("Load companies") }
            if (companies.isNotEmpty()) {
                var expanded by remember { mutableStateOf(false) }
                Box {
                    OutlinedButton(onClick = { expanded = true }) { Text(companies.firstOrNull { it.path == companyPath }?.name ?: "Choose company") }
                    DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                        companies.forEach { company ->
                            DropdownMenuItem(text = { Text(company.name) }, onClick = {
                                companyPath = company.path; expanded = false
                            })
                        }
                    }
                }
            }
            OutlinedTextField(value = username, onValueChange = { username = it }, label = { Text("Username") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = password, onValueChange = { password = it }, label = { Text("Password") }, modifier = Modifier.fillMaxWidth())
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    run {
                        api.server = server
                        api.login(companyPath, username, password)
                        signedIn = true
                        status = "Signed in as ${api.username} (${api.role})."
                        loadPanel("dashboard")
                    }
                }) { Text("Sign in") }
                OutlinedButton(onClick = {
                    run {
                        api.server = server
                        api.setup(companyPath, username, password)
                        status = "Admin created. Sign in now."
                    }
                }) { Text("Create first admin") }
            }
        } else {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("${api.username} (${api.role})", modifier = Modifier.weight(1f))
                OutlinedButton(onClick = {
                    run { api.logout(); signedIn = false; status = "Signed out."; output = "" }
                }) { Text("Sign out") }
            }
            ScrollableTabRow(selectedTabIndex = PANELS.indexOfFirst { it.second == panel }.coerceAtLeast(0)) {
                PANELS.forEach { (label, key) ->
                    Tab(selected = panel == key, onClick = { loadPanel(key) }, text = { Text(label) })
                }
            }
            when (panel) {
                "journal" -> JournalForm(api, onPosted = { loadPanel("journal") })
                "accounts" -> AccountForm(api, onSaved = { loadPanel("accounts") })
                "banking" -> BankingForm(api, onSaved = { loadPanel("banking") }, onResult = { output = it })
                "payroll" -> PayrollForm(api, onSaved = { loadPanel("payroll") }, onResult = { output = it })
                "taxes" -> TaxForm(api, onResult = { output = it })
                "assets" -> AssetForm(api, onSaved = { loadPanel("assets") })
                "loans" -> LoanForm(api, onSaved = { loadPanel("loans") })
                "users" -> UserForm(api, onSaved = { loadPanel("users") })
                "parties" -> PartyForm(api, onSaved = { loadPanel("parties") })
                "documents" -> DocumentForm(api, onSaved = { loadPanel("documents") })
                "attachments" -> AttachmentForm(api, onSaved = { loadPanel("attachments") })
                "benchmarks" -> BenchmarkForm(api, onSaved = { loadPanel("benchmarks") })
                "backups" -> BackupForm(api, onResult = { output = it })
                "ai" -> AiForm(api, onResult = { output = it })
            }
            if (output.isNotBlank()) {
                Spacer(Modifier.height(8.dp))
                Text(output, style = MaterialTheme.typography.bodySmall)
            }
        }
        if (status.isNotBlank()) {
            Spacer(Modifier.height(8.dp))
            Text(status, color = MaterialTheme.colorScheme.error)
        }
    }
}

@Composable
private fun JournalForm(api: ApiClient, onPosted: () -> Unit) {
    val scope = rememberCoroutineScope()
    var date by remember { mutableStateOf("2026-01-01") }
    var description by remember { mutableStateOf("") }
    var debitAccount by remember { mutableStateOf("") }
    var debitAmount by remember { mutableStateOf("") }
    var creditAccount by remember { mutableStateOf("") }
    var creditAmount by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("New journal entry", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = date, onValueChange = { date = it }, label = { Text("Date (YYYY-MM-DD)") })
        OutlinedTextField(value = description, onValueChange = { description = it }, label = { Text("Description") })
        OutlinedTextField(value = debitAccount, onValueChange = { debitAccount = it }, label = { Text("Debit account id") })
        OutlinedTextField(value = debitAmount, onValueChange = { debitAmount = it }, label = { Text("Debit amount") })
        OutlinedTextField(value = creditAccount, onValueChange = { creditAccount = it }, label = { Text("Credit account id") })
        OutlinedTextField(value = creditAmount, onValueChange = { creditAmount = it }, label = { Text("Credit amount") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) {
                        api.postJournal(date, description, debitAccount, debitAmount, creditAccount, creditAmount)
                    }
                    onPosted()
                    ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Post entry") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun AssetForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var id by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var acquired by remember { mutableStateOf("") }
    var cost by remember { mutableStateOf("") }
    var reason by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Add fixed asset", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = id, onValueChange = { id = it }, label = { Text("Asset ID") })
        OutlinedTextField(value = description, onValueChange = { description = it }, label = { Text("Description") })
        OutlinedTextField(value = acquired, onValueChange = { acquired = it }, label = { Text("Acquired (YYYY-MM-DD)") })
        OutlinedTextField(value = cost, onValueChange = { cost = it }, label = { Text("Cost") })
        OutlinedTextField(value = reason, onValueChange = { reason = it }, label = { Text("Depreciable reason") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.saveAsset(id, description, acquired, cost, reason) }
                    onSaved()
                    ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Save asset") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun LoanForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var id by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var principal by remember { mutableStateOf("") }
    var rate by remember { mutableStateOf("") }
    var periods by remember { mutableStateOf("12") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Add loan", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = id, onValueChange = { id = it }, label = { Text("Loan ID") })
        OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("Name") })
        OutlinedTextField(value = principal, onValueChange = { principal = it }, label = { Text("Principal") })
        OutlinedTextField(value = rate, onValueChange = { rate = it }, label = { Text("Annual rate (0.05 = 5%)") })
        OutlinedTextField(value = periods, onValueChange = { periods = it }, label = { Text("Periods") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.saveLoan(id, name, principal, rate, periods.toIntOrNull() ?: 0) }
                    onSaved()
                    ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Save loan") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun AccountForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf("") }
    var kind by remember { mutableStateOf("EXPENSE") }
    var code by remember { mutableStateOf("") }
    var parentId by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Add account", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("Name") })
        OutlinedTextField(value = kind, onValueChange = { kind = it }, label = { Text("Type: BANK, CASH, ASSET, LIABILITY, EQUITY, INCOME or EXPENSE") })
        OutlinedTextField(value = code, onValueChange = { code = it }, label = { Text("Code") })
        OutlinedTextField(value = parentId, onValueChange = { parentId = it }, label = { Text("Parent account id (optional)") })
        OutlinedTextField(value = description, onValueChange = { description = it }, label = { Text("Description") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.createAccount(name, kind, code, parentId, description) }
                    onSaved(); ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Create account") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun BankingForm(api: ApiClient, onSaved: () -> Unit, onResult: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var bankAccountId by remember { mutableStateOf("") }
    var fileName by remember { mutableStateOf("bank.csv") }
    var content by remember { mutableStateOf("") }
    var dateColumn by remember { mutableStateOf("date") }
    var amountColumn by remember { mutableStateOf("amount") }
    var payeeColumn by remember { mutableStateOf("description") }
    var providerId by remember { mutableStateOf("") }
    var categoryAccountId by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Bank statement import (OFX, QIF or CSV text)", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = bankAccountId, onValueChange = { bankAccountId = it }, label = { Text("Bank account id") })
        OutlinedTextField(value = fileName, onValueChange = { fileName = it }, label = { Text("File name (ending .csv needs the columns below)") })
        OutlinedTextField(value = dateColumn, onValueChange = { dateColumn = it }, label = { Text("CSV date column") })
        OutlinedTextField(value = amountColumn, onValueChange = { amountColumn = it }, label = { Text("CSV amount column") })
        OutlinedTextField(value = payeeColumn, onValueChange = { payeeColumn = it }, label = { Text("CSV description column") })
        OutlinedTextField(value = content, onValueChange = { content = it }, label = { Text("Statement file text") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) {
                        val mapping = if (fileName.lowercase().endsWith(".csv")) {
                            JSONObject().put("name", "android-import").put("fields", JSONObject()
                                .put("date", dateColumn).put("amount", amountColumn).put("payee", payeeColumn))
                        } else null
                        api.importBankStatement(bankAccountId, fileName, content.toByteArray(Charsets.UTF_8), mapping)
                    }
                    onSaved(); ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Import statement") }
        OutlinedTextField(value = providerId, onValueChange = { providerId = it }, label = { Text("Bank line id") })
        OutlinedTextField(value = categoryAccountId, onValueChange = { categoryAccountId = it }, label = { Text("Offset account id") })
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = {
                scope.launch {
                    message = try {
                        withContext(Dispatchers.IO) { api.bankCategorise(providerId, categoryAccountId) }
                        onSaved(); ""
                    } catch (error: Exception) { "Error: ${error.message}" }
                }
            }) { Text("Categorise") }
            OutlinedButton(onClick = {
                scope.launch {
                    message = try {
                        withContext(Dispatchers.IO) { onResult(api.bankPost(providerId)) }; ""
                    } catch (error: Exception) { "Error: ${error.message}" }
                }
            }) { Text("Post line") }
        }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun PayrollForm(api: ApiClient, onSaved: () -> Unit, onResult: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var runId by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Pay run actions", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = runId, onValueChange = { runId = it }, label = { Text("Run id") })
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = {
                scope.launch {
                    message = try {
                        withContext(Dispatchers.IO) { api.approvePayRun(runId) }
                        onSaved(); ""
                    } catch (error: Exception) { "Error: ${error.message}" }
                }
            }) { Text("Approve") }
            OutlinedButton(onClick = {
                scope.launch {
                    message = try {
                        withContext(Dispatchers.IO) { onResult(api.postPayRun(runId)) }; ""
                    } catch (error: Exception) { "Error: ${error.message}" }
                }
            }) { Text("Post to ledger") }
            OutlinedButton(onClick = {
                scope.launch {
                    message = try {
                        withContext(Dispatchers.IO) { onResult(api.createPayrollAccounts()) }; ""
                    } catch (error: Exception) { "Error: ${error.message}" }
                }
            }) { Text("Create accounts") }
        }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun TaxForm(api: ApiClient, onResult: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var year by remember { mutableStateOf("2026") }
    var wages by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Employer payroll tax estimate (not for filing)", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = year, onValueChange = { year = it }, label = { Text("Year") })
        OutlinedTextField(value = wages, onValueChange = { wages = it }, label = { Text("Wages per employee, comma separated") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { onResult(api.taxEstimate(year.toIntOrNull() ?: 2026, wages)) }; ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Estimate") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun PartyForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var kind by remember { mutableStateOf("customer") }
    var name by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Add customer or vendor", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = kind, onValueChange = { kind = it }, label = { Text("Kind: customer or vendor") })
        OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("Name") })
        OutlinedTextField(value = email, onValueChange = { email = it }, label = { Text("Email") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.saveParty(kind, name, email) }
                    onSaved(); ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Save party") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun DocumentForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var kind by remember { mutableStateOf("AR") }
    var partyId by remember { mutableStateOf("") }
    var amount by remember { mutableStateOf("") }
    var postedOn by remember { mutableStateOf("2026-01-01") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("New invoice or bill (unposted)", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = kind, onValueChange = { kind = it }, label = { Text("Kind: AR (invoice) or AP (bill)") })
        OutlinedTextField(value = partyId, onValueChange = { partyId = it }, label = { Text("Party id") })
        OutlinedTextField(value = amount, onValueChange = { amount = it }, label = { Text("Amount") })
        OutlinedTextField(value = postedOn, onValueChange = { postedOn = it }, label = { Text("Date (YYYY-MM-DD)") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.createDocument(kind, partyId, amount, postedOn) }
                    onSaved(); ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Save document") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun AttachmentForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var transactionId by remember { mutableStateOf("") }
    var fileName by remember { mutableStateOf("note.txt") }
    var text by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Add attachment to the company file", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = transactionId, onValueChange = { transactionId = it }, label = { Text("Transaction id") })
        OutlinedTextField(value = fileName, onValueChange = { fileName = it }, label = { Text("File name") })
        OutlinedTextField(value = text, onValueChange = { text = it }, label = { Text("Text content (saved as UTF-8 bytes)") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.addAttachment(transactionId, fileName, text.toByteArray(Charsets.UTF_8)) }
                    onSaved(); ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Save attachment") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun BenchmarkForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var metric by remember { mutableStateOf("") }
    var value by remember { mutableStateOf("") }
    var unit by remember { mutableStateOf("USD") }
    var source by remember { mutableStateOf("") }
    var asOf by remember { mutableStateOf("2026-01-01") }
    var limits by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Add benchmark (caller supplied)", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = metric, onValueChange = { metric = it }, label = { Text("Metric") })
        OutlinedTextField(value = value, onValueChange = { value = it }, label = { Text("Value") })
        OutlinedTextField(value = unit, onValueChange = { unit = it }, label = { Text("Unit") })
        OutlinedTextField(value = source, onValueChange = { source = it }, label = { Text("Source") })
        OutlinedTextField(value = asOf, onValueChange = { asOf = it }, label = { Text("As of (YYYY-MM-DD)") })
        OutlinedTextField(value = limits, onValueChange = { limits = it }, label = { Text("Limits") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.saveBenchmark(metric, value, unit, source, asOf, limits) }
                    onSaved(); ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Save benchmark") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun BackupForm(api: ApiClient, onResult: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var folder by remember { mutableStateOf("") }
    var keep by remember { mutableStateOf("30") }
    var days by remember { mutableStateOf("7") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Scheduled external backup", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = folder, onValueChange = { folder = it }, label = { Text("External folder (outside company folder)") })
        OutlinedTextField(value = keep, onValueChange = { keep = it }, label = { Text("Keep last backups") })
        OutlinedTextField(value = days, onValueChange = { days = it }, label = { Text("Interval days") })
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = {
                scope.launch {
                    message = try {
                        withContext(Dispatchers.IO) { api.saveBackupSchedule(folder, keep.toIntOrNull() ?: 30, days.toIntOrNull() ?: 7) }
                        "Schedule saved."
                    } catch (error: Exception) { "Error: ${error.message}" }
                }
            }) { Text("Save schedule") }
            OutlinedButton(onClick = {
                scope.launch {
                    message = try {
                        withContext(Dispatchers.IO) { onResult(api.runBackup(true)) }; ""
                    } catch (error: Exception) { "Error: ${error.message}" }
                }
            }) { Text("Back up now") }
        }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun AiForm(api: ApiClient, onResult: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var question by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Bookkeeper assistant (proposals only)", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = question, onValueChange = { question = it }, label = { Text("Question") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { onResult(api.askAi(question, false)) }; ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Ask") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun UserForm(api: ApiClient, onSaved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var role by remember { mutableStateOf("user") }
    var message by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Add user (admin only)", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(value = username, onValueChange = { username = it }, label = { Text("Username") })
        OutlinedTextField(value = password, onValueChange = { password = it }, label = { Text("Password (8+ characters)") })
        OutlinedTextField(value = role, onValueChange = { role = it }, label = { Text("Role: user, manager or admin") })
        Button(onClick = {
            scope.launch {
                message = try {
                    withContext(Dispatchers.IO) { api.addUser(username, password, role) }
                    onSaved()
                    ""
                } catch (error: Exception) { "Error: ${error.message}" }
            }
        }) { Text("Add user") }
        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.error)
    }
}
