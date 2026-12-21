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
    "Reports" to "reports", "Assets" to "assets", "Loans" to "loans",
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
                "dashboard" -> api.dashboard()
                "accounts" -> api.accounts().let { (names, types) ->
                    names.entries.joinToString("\n") { (id, label) -> "$label  [${types[id] ?: ""}]" }.ifEmpty { "No accounts." }
                }
                "journal" -> api.postings().joinToString("\n") { "${it.date}  ${it.description}  ${it.splits}" }.ifEmpty { "No saved postings." }
                "reports" -> api.report("profit_and_loss", "2026-01-01", "2026-12-31")
                "assets" -> api.assets().joinToString("\n") { "${it.id}: ${it.description} (${it.cost})" }.ifEmpty { "No saved fixed assets." }
                "loans" -> api.loans().joinToString("\n") { "${it.id}: ${it.name} ${it.principal} @ ${it.rate} x ${it.periods}" }.ifEmpty { "No saved loans." }
                "taxora" -> api.taxora()
                "users" -> api.users().joinToString("\n") { "${it.username} (${it.role})${if (it.active) "" else " inactive"}" }.ifEmpty { "No users." }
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
                "assets" -> AssetForm(api, onSaved = { loadPanel("assets") })
                "loans" -> LoanForm(api, onSaved = { loadPanel("loans") })
                "users" -> UserForm(api, onSaved = { loadPanel("users") })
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
