# UiPath Enterprise Bot Features — Complete Reference Guide

> This document covers every major UiPath feature used by enterprises to build automation bots.
> Organized by category so teams can quickly find the activity, capability, or integration they need.

---

## Table of Contents

1. [Email Automation](#1-email-automation)
2. [Excel & Spreadsheet Automation](#2-excel--spreadsheet-automation)
3. [Web Automation (Browser)](#3-web-automation-browser)
4. [Desktop / Windows UI Automation](#4-desktop--windows-ui-automation)
5. [PDF Automation](#5-pdf-automation)
6. [Database Automation](#6-database-automation)
7. [File & Folder Management](#7-file--folder-management)
8. [SAP Automation](#8-sap-automation)
9. [Citrix / Virtual Environment Automation](#9-citrix--virtual-environment-automation)
10. [Data Scraping & Table Extraction](#10-data-scraping--table-extraction)
11. [OCR & Document Understanding](#11-ocr--document-understanding)
12. [Orchestrator Integration](#12-orchestrator-integration)
13. [Queues & Transaction Processing (REFramework)](#13-queues--transaction-processing-reframework)
14. [API & Web Services (HTTP/REST/SOAP)](#14-api--web-services-httprestsoap)
15. [Credential Management (Assets & Vault)](#15-credential-management-assets--vault)
16. [Control Flow & Logic](#16-control-flow--logic)
17. [Data Manipulation & Collections](#17-data-manipulation--collections)
18. [String & Regex Operations](#18-string--regex-operations)
19. [Date & Time Handling](#19-date--time-handling)
20. [User Interaction & Notifications](#20-user-interaction--notifications)
21. [Image & Computer Vision Automation](#21-image--computer-vision-automation)
22. [Terminal / Mainframe Automation](#22-terminal--mainframe-automation)
23. [Word Document Automation](#23-word-document-automation)
24. [PowerPoint Automation](#24-powerpoint-automation)
25. [Process Mining & Task Capture](#25-process-mining--task-capture)
26. [Testing & Debugging Tools](#26-testing--debugging-tools)
27. [AI Center & Machine Learning Integration](#27-ai-center--machine-learning-integration)
28. [Action Center & Human-in-the-Loop](#28-action-center--human-in-the-loop)
29. [Triggers & Scheduling](#29-triggers--scheduling)
30. [Logging & Error Handling](#30-logging--error-handling)
31. [Workflow Invocation & Reusability](#31-workflow-invocation--reusability)
32. [Windows Clipboard & Keyboard Shortcuts](#32-windows-clipboard--keyboard-shortcuts)
33. [FTP / SFTP Automation](#33-ftp--sftp-automation)
34. [SharePoint Automation](#34-sharepoint-automation)
35. [Salesforce Automation](#35-salesforce-automation)
36. [Google Workspace Automation](#36-google-workspace-automation)
37. [Microsoft 365 / Teams / OneDrive](#37-microsoft-365--teams--onedrive)
38. [UiPath Apps & Integration Service](#38-uipath-apps--integration-service)
39. [Attended vs Unattended Automation](#39-attended-vs-unattended-automation)
40. [Security & Governance](#40-security--governance)

---

## 1. Email Automation

### Outlook (Desktop Client)
| Activity | Description |
|---|---|
| **Get Outlook Mail Messages** | Reads emails from Outlook inbox or any specified folder |
| **Send Outlook Mail Message** | Sends an email via Outlook with To, CC, BCC, Subject, Body, Attachments |
| **Reply to Outlook Mail Message** | Replies to an existing email thread |
| **Forward Outlook Mail Message** | Forwards an email to new recipients |
| **Move Outlook Mail Message** | Moves email to another Outlook folder |
| **Delete Outlook Mail Message** | Deletes an email permanently or moves to Deleted Items |
| **Mark Outlook Mail Message as Read/Unread** | Changes the read status of an email |
| **Save Outlook Mail Message** | Saves email as `.msg` or `.eml` file |
| **Get Outlook Mail Message** | Retrieves a single email object for processing |
| **Create Outlook Mail Message** | Constructs a MailMessage object without sending |
| **Set Outlook Mail Message Category** | Assigns an Outlook color category to emails |

### SMTP / IMAP / POP3 (Protocol-based)
| Activity | Description |
|---|---|
| **Send SMTP Mail Message** | Sends email via SMTP — works with any mail server (Gmail, Yahoo, etc.) |
| **Get IMAP Mail Messages** | Reads emails using IMAP protocol |
| **Get POP3 Mail Messages** | Reads emails using POP3 protocol |
| **Move IMAP Mail Message** | Moves an IMAP email to a different folder |
| **Delete IMAP Mail Message** | Deletes an email via IMAP |
| **Mark IMAP Mail Message as Read** | Marks IMAP email as read |

### Exchange (EWS)
| Activity | Description |
|---|---|
| **Get Exchange Mail Messages** | Reads emails from Exchange server |
| **Send Exchange Mail Message** | Sends via Exchange Web Services |
| **Move Exchange Mail Message** | Moves emails between Exchange folders |
| **Delete Exchange Mail Message** | Deletes email from Exchange |

### Common Email Properties
- **MailMessage.Subject** — Email subject text
- **MailMessage.Body** — Plain text or HTML body
- **MailMessage.From** / **MailMessage.To** — Sender and recipient addresses
- **MailMessage.Attachments** — List of file attachments
- **MailMessage.Date** — Date and time received
- **MailMessage.Headers** — Raw email headers
- **MailMessage.IsBodyHtml** — Boolean for HTML body

---

## 2. Excel & Spreadsheet Automation

### UiPath Excel Application Scope (Legacy)
| Activity | Description |
|---|---|
| **Excel Application Scope** | Opens an Excel file; all Excel activities run inside this scope |
| **Read Range** | Reads a cell range into a DataTable |
| **Write Range** | Writes a DataTable or value to a range |
| **Read Cell** | Reads the value of a single cell |
| **Write Cell** | Writes a value to a single cell |
| **Read Column** | Reads an entire column into a List |
| **Write Column** | Writes a list of values into a column |
| **Read Row** | Reads an entire row into a List |
| **Append Range** | Appends data to the end of an existing sheet |
| **Get Last Row** | Returns the index of the last used row |
| **Insert/Delete Rows** | Inserts or removes rows at a specified position |
| **Insert/Delete Columns** | Inserts or removes columns |
| **Delete Range** | Clears or deletes a range of cells |
| **Copy Sheet** | Copies a worksheet to another workbook |
| **Add Sheet** | Creates a new worksheet in the workbook |
| **Remove Sheet** | Deletes a worksheet from the workbook |
| **Rename Sheet** | Renames a worksheet |
| **Sort Range** | Sorts data in a range by one or more columns |
| **Filter Range** | Applies auto-filter to a range |
| **Save Workbook** | Saves the current Excel workbook |
| **Save Workbook As** | Saves workbook to a new file path |
| **Close Workbook** | Closes the Excel file |
| **Select Range** | Programmatically selects a cell range |
| **Get Cell Color** | Retrieves background color of a cell |
| **Set Cell Color** | Sets background color of a cell |
| **Format Cells** | Applies number formats, fonts, borders to cells |
| **Auto Fill Range** | Fills a range using Excel's AutoFill handle |
| **Execute Macro** | Runs a VBA macro inside the workbook |
| **Get Named Range** | Gets cell reference by named range |
| **Lookup Range** | Performs VLOOKUP-style search on a DataTable |
| **Clear Sheet** | Removes all content from a sheet |
| **Protect Sheet** | Password-protects a worksheet |
| **Unprotect Sheet** | Removes sheet protection |

### Modern Excel Activities (v22+)
| Activity | Description |
|---|---|
| **Use Excel File** | Modern scope for Excel operations |
| **Read Range Workbook** | Reads range without opening Excel UI |
| **Write Range Workbook** | Writes range without opening Excel UI |
| **For Each Excel Row** | Iterates through rows in a table/range |
| **Append Range Workbook** | Appends rows to a sheet |
| **Create Table** | Creates an Excel Table (ListObject) |
| **Get Table Range** | Gets the cell range of a named Table |

### CSV / Data File Automation
| Activity | Description |
|---|---|
| **Read CSV** | Reads a CSV file into a DataTable |
| **Write CSV** | Writes a DataTable to a CSV file |
| **Append to CSV** | Appends rows to an existing CSV file |

---

## 3. Web Automation (Browser)

### Browser Scope & Navigation
| Activity | Description |
|---|---|
| **Open Browser** | Launches Chrome, Firefox, Edge, or IE |
| **Attach Browser** | Attaches to an already open browser window |
| **Close Browser** | Closes the browser |
| **Navigate To** | Goes to a specified URL |
| **Go Back / Go Forward** | Browser navigation buttons |
| **Refresh Browser** | Reloads the current page |
| **Get URL** | Returns the current browser URL |
| **Take Screenshot** | Captures a screenshot of the page |

### UI Interaction (Web)
| Activity | Description |
|---|---|
| **Click** | Clicks any web element (button, link, checkbox, etc.) |
| **Double Click** | Double-clicks a web element |
| **Right Click** | Right-clicks for context menus |
| **Type Into** | Types text into an input field |
| **Send Hotkey** | Sends keyboard shortcuts to the browser |
| **Set Web Attribute** | Sets an HTML attribute value on an element |
| **Get Web Attribute** | Reads an HTML attribute value |
| **Check / Uncheck** | Checks or unchecks a checkbox |
| **Select Item** | Selects an option in a dropdown (`<select>`) |
| **Select Multiple Items** | Selects multiple options in a multi-select |
| **Hover** | Hovers the mouse over a web element |
| **Focus** | Gives focus to a web element |
| **Scroll Into View** | Scrolls the element into the visible area |
| **Wait for Page Load** | Waits until the page fully loads |
| **Wait Element Vanish** | Waits for an element to disappear |
| **Wait Element Appear** | Waits for an element to appear on page |
| **Find Element** | Searches for a UI element, returns UIElement |
| **Element Exists** | Returns True/False whether element is present |
| **Inject JS Script** | Executes JavaScript code on the page |
| **Get Full Text (Web)** | Extracts visible text from a web element |
| **Get Text** | Gets inner text of a web element |
| **Get HTML** | Returns the innerHTML of an element |
| **Highlight** | Highlights a UI element on screen |

### Selectors (Web)
- **Strict Selectors** — Exact attribute match
- **Fuzzy Selectors** — Partial attribute matching
- **CSS Selectors** — CSS path-based targeting
- **XPath Selectors** — XPath expression targeting
- **Anchor-based Selectors** — Relative positioning anchors
- **Dynamic Selectors** — Variables embedded inside selector strings

---

## 4. Desktop / Windows UI Automation

### Application Scope
| Activity | Description |
|---|---|
| **Open Application** | Launches a Windows desktop app (.exe) |
| **Attach Window** | Attaches to a running application window |
| **Close Application** | Closes a desktop application |
| **Use Application/Browser** (Modern) | Unified scope for desktop and browser |

### UI Interaction (Desktop)
| Activity | Description |
|---|---|
| **Click** | Clicks any UI element in a Windows app |
| **Double Click** | Double-clicks on a UI element |
| **Right Click** | Right-clicks for context menus |
| **Type Into** | Types text into text fields |
| **Send Hotkey** | Sends keyboard shortcuts (Ctrl+C, Alt+F4, etc.) |
| **Set Text** | Sets text directly without simulating keystrokes |
| **Get Text** | Reads text from a UI element |
| **Get Value** | Reads a numeric/string value |
| **Set Focus** | Focuses on a UI control |
| **Check** | Checks a checkbox or radio button |
| **Select Item** | Selects from a Windows ComboBox or ListBox |
| **Find Children** | Finds all child elements of a container |
| **Get Position** | Returns screen coordinates of a UI element |
| **Move Window** | Moves a window to given coordinates |
| **Resize Window** | Resizes an application window |
| **Maximize/Minimize Window** | Maximizes or minimizes the window |
| **Wait for Ready** | Waits until the app reaches a ready state |
| **Verify Execution** | Verifies that an action was executed correctly |

### Window & Process Management
| Activity | Description |
|---|---|
| **Kill Process** | Terminates a running process by name |
| **Start Process** | Starts an application process |
| **Get Processes** | Returns a list of running processes |
| **Wait Process** | Waits for a process to start or stop |
| **Close Application** | Gracefully closes a window |

---

## 5. PDF Automation

| Activity | Description |
|---|---|
| **Read PDF Text** | Extracts text from a PDF file |
| **Read PDF with OCR** | Reads scanned/image-based PDFs using OCR |
| **Get Number of Pages** | Returns page count of a PDF |
| **Join PDFs** | Merges multiple PDF files into one |
| **Split PDF** | Splits PDF into individual pages or ranges |
| **Extract PDF Page** | Extracts specific page(s) to a new PDF |
| **PDF to Image** | Converts PDF pages to image files |
| **Manage PDF Password** | Adds or removes password from a PDF |
| **Fill PDF Form** | Fills PDF form fields programmatically |
| **Read PDF Form Fields** | Reads values from PDF form fields |
| **Stamp PDF** | Adds text/image stamps or watermarks |
| **Sign PDF** | Applies digital signature to a PDF |

---

## 6. Database Automation

| Activity | Description |
|---|---|
| **Connect** | Establishes connection to a database |
| **Disconnect** | Closes the database connection |
| **Execute Non Query** | Runs INSERT, UPDATE, DELETE SQL commands |
| **Execute Query** | Runs SELECT query; returns DataTable |
| **Execute Scalar** | Runs a query returning a single value |
| **Execute Stored Procedure** | Calls a database stored procedure |
| **Bulk Copy** | Bulk-inserts a DataTable into a SQL table |
| **Start Transaction** | Begins a database transaction |
| **Commit Transaction** | Commits the current transaction |
| **Rollback Transaction** | Rolls back the current transaction |

### Supported Databases
- Microsoft SQL Server
- Oracle Database
- MySQL / MariaDB
- PostgreSQL
- IBM DB2
- SQLite
- OLE DB / ODBC connections

---

## 7. File & Folder Management

| Activity | Description |
|---|---|
| **Copy File** | Copies a file to a destination |
| **Move File** | Moves a file to a new location |
| **Delete File** | Deletes a file permanently |
| **Rename File** | Renames a file |
| **File Exists** | Returns True/False if a file exists |
| **Get File Info** | Returns file metadata (size, dates, attributes) |
| **Read Text File** | Reads content of a `.txt` or any text file |
| **Write Text File** | Writes text content to a file |
| **Append Line** | Appends a line to an existing text file |
| **Read JSON File** | Reads and parses a JSON file |
| **Write JSON File** | Serializes data to a JSON file |
| **Read XML File** | Reads and parses an XML file |
| **Write XML File** | Writes data as an XML file |
| **Create Directory** | Creates a new folder |
| **Delete Directory** | Deletes a folder (optionally recursive) |
| **Directory Exists** | Returns True/False if a folder exists |
| **Get Files** | Returns list of files in a directory |
| **Get Folders** | Returns list of subfolders |
| **Path Exists** | Checks if a path exists |
| **Compress/Zip Files** | Creates a ZIP archive of files |
| **Extract/Unzip Archive** | Extracts a ZIP or other archive |
| **Watch File Changes** | Monitors a file for changes (triggers) |
| **Watch Folder Changes** | Monitors a folder for new/changed files |
| **Get Environment Variable** | Reads a Windows environment variable |
| **Set Environment Variable** | Sets a Windows environment variable |

---

## 8. SAP Automation

| Activity | Description |
|---|---|
| **SAP Logon** | Logs into the SAP GUI client |
| **Click SAP Element** | Clicks controls within SAP screens |
| **Type Into SAP** | Enters text in SAP fields |
| **Select SAP Item** | Selects from SAP dropdowns/comboboxes |
| **Get SAP Text** | Reads text from SAP screen elements |
| **Call SAP Transaction** | Navigates to a SAP transaction code (T-code) |
| **SAP Table Scraping** | Extracts data from SAP internal tables/ALV grids |
| **SAP BAPI / RFC Call** | Calls SAP Business APIs remotely |
| **Navigate SAP Menu** | Traverses the SAP menu hierarchy |
| **Get SAP Window** | Gets the active SAP window handle |
| **SAP Status Bar** | Reads SAP status bar messages |
| **Upload File to SAP** | Uploads documents into SAP modules |

### SAP Scripting API Integration
- Enabled via SAP GUI Scripting settings
- Works with all standard SAP modules: FI, CO, MM, SD, HR, PP, WM

---

## 9. Citrix / Virtual Environment Automation

| Activity | Description |
|---|---|
| **Image Exists** | Checks if an image pattern exists on screen |
| **Find Image** | Finds and returns position of an image |
| **Click Image** | Clicks based on image recognition |
| **Type Into (Image)** | Types after locating via image matching |
| **Send Keys (Citrix)** | Sends keystrokes in virtual environments |
| **Get Text with OCR** | Reads text via OCR in Citrix sessions |
| **Screen Scraping (Citrix)** | Extracts text from remote desktop screens |
| **Wait for Image** | Pauses until an image appears on screen |
| **Highlight (Citrix)** | Highlights a region of the screen |

### Supported Virtual Environments
- Citrix XenApp / XenDesktop
- VMware Horizon
- Microsoft Remote Desktop (RDS/RDP)
- Amazon WorkSpaces
- VNC sessions

---

## 10. Data Scraping & Table Extraction

| Activity | Description |
|---|---|
| **Data Scraping Wizard** | Visual wizard to extract structured data from web/desktop |
| **Extract Structured Data** | Programmatic extraction of tables from UI |
| **Get Full Text** | Extracts all visible text from a region |
| **Screen Scraping** | Captures visible text using native, OCR, or FullText methods |
| **Extract Table** | Reads an HTML table into a DataTable |
| **Get Text** | Gets text from a specific UI element |
| **Find Text Position** | Finds position of a text substring in a string |

### Scraping Methods
- **FullText** — Fast, accurate for native text rendering
- **Native** — Based on accessibility APIs
- **OCR (Google/Microsoft/Omnipage/ABBYY)** — For non-selectable / image text

---

## 11. OCR & Document Understanding

### OCR Engines
| Engine | Description |
|---|---|
| **UiPath Screen OCR** | Default OCR; works on-screen |
| **Microsoft OCR** | Uses Windows built-in OCR engine |
| **Google Cloud Vision OCR** | Cloud-based; excellent accuracy |
| **ABBYY FineReader OCR** | Enterprise OCR; best for complex docs |
| **Omnipage OCR** | For structured document OCR |
| **Tesseract OCR** | Open-source OCR engine |

### Document Understanding Activities
| Activity | Description |
|---|---|
| **Digitize Document** | Converts document to digital format using OCR |
| **Classify Document** | Classifies document type (invoice, PO, receipt, etc.) |
| **Extract Document Data** | Extracts fields from classified documents |
| **Validate Document (Action Center)** | Routes to human validator when confidence is low |
| **Train Classifier** | Trains ML classifier on document samples |
| **Train Extractor** | Trains ML extractor for custom fields |
| **Export Extraction Results** | Exports extracted data to DataTable/JSON |
| **Document OCR** | OCR specific to document files |
| **Present Validation Station** | Shows validation UI to a human reviewer |

### Document Types Supported
- Invoices, Purchase Orders, Receipts
- Bank Statements, Insurance Forms
- Utility Bills, Tax Documents
- ID Cards, Passports, Certificates
- Custom Document Types (trainable)

---

## 12. Orchestrator Integration

| Activity | Description |
|---|---|
| **Add Queue Item** | Pushes a new item to an Orchestrator Queue |
| **Bulk Add Queue Items** | Adds multiple items to a queue at once |
| **Get Queue Items** | Retrieves items from a Queue |
| **Get Queue Item** | Retrieves a single queue item |
| **Set Transaction Status** | Marks a transaction as Successful/Failed/Abandoned |
| **Add Queue Item Reference** | Links a queue item to a reference ID |
| **Send Process Heartbeat** | Sends heartbeat to Orchestrator for long processes |
| **Set Asset** | Updates the value of an Orchestrator Asset |
| **Get Asset** | Retrieves an Orchestrator Asset value |
| **Get Credential** | Retrieves username/password from Orchestrator |
| **Create Asset** | Creates a new Orchestrator Asset |
| **Delete Asset** | Removes an Orchestrator Asset |
| **Add Log Fields** | Adds custom fields to Orchestrator logs |
| **Delete Log Fields** | Removes custom log fields |
| **Start Job** | Triggers another Orchestrator process/job |
| **Stop Job** | Stops a running job |
| **Get Jobs** | Returns a list of jobs with filters |
| **Get Robots** | Returns available robot information |
| **Upload Storage File** | Uploads file to Orchestrator Storage Bucket |
| **Download Storage File** | Downloads file from Orchestrator Storage Bucket |
| **List Storage Files** | Lists files in a Storage Bucket |
| **Delete Storage File** | Deletes a file from Storage Bucket |

---

## 13. Queues & Transaction Processing (REFramework)

### Queue Management
- **Queue** — A collection of transaction items in Orchestrator
- **Queue Item** — Individual unit of work with specific data and priority
- **Retry Count** — Automatic retry on failure
- **SLA Deadline** — Due date for queue item processing
- **Reference** — Unique ID for deduplication
- **Specific Content** — Custom data payload (Dictionary)
- **Output Data** — Results stored back after processing

### REFramework States
| State | Description |
|---|---|
| **Initialization** | Sets up config, opens apps, creates connections |
| **Get Transaction Data** | Fetches next item from queue or data source |
| **Process Transaction** | Performs the actual business logic |
| **End Process** | Closes apps, final cleanup |

### Transaction Statuses
- **Successful** — Transaction completed without errors
- **Business Rule Exception (BRE)** — Expected failure; not retried
- **Application Exception** — Unexpected failure; eligible for retry
- **Abandoned** — Robot stopped mid-processing
- **Retried** — Item being re-attempted after failure

---

## 14. API & Web Services (HTTP/REST/SOAP)

### HTTP Client Activities
| Activity | Description |
|---|---|
| **HTTP Request** | Makes GET, POST, PUT, DELETE, PATCH calls |
| **HTTP Client (Scope)** | Sets base URL, auth, and headers for multiple calls |
| **Upload File (HTTP)** | Uploads file via multipart/form-data |
| **Download File (HTTP)** | Downloads file from a URL |
| **Web API Authentication** | OAuth2, API Key, Bearer Token, Basic Auth |

### Request Configuration
- **Method** — GET / POST / PUT / DELETE / PATCH / HEAD
- **Headers** — Custom HTTP headers (Content-Type, Authorization)
- **Body** — JSON, XML, FormData, Raw text
- **Query Parameters** — Appended to the URL
- **Response** — Output as String, DataTable, or JObject
- **Status Code** — HTTP response code check

### JSON Handling
| Activity | Description |
|---|---|
| **Deserialize JSON** | Parses JSON string to JObject/JArray |
| **Serialize JSON** | Converts object to JSON string |
| **Get JSON Value** | Reads a value from JObject using key |
| **JSON Path Query** | Queries JSON using JSONPath expressions |

### XML Handling
| Activity | Description |
|---|---|
| **Deserialize XML** | Parses XML string to XDocument |
| **Serialize XML** | Converts XDocument to XML string |
| **Read XML Attribute** | Reads attribute from XML node |
| **Write XML Attribute** | Sets attribute on XML node |

### SOAP Web Services
- **Import WSDL** — Auto-generates activities from WSDL definition
- **Invoke Web Method** — Calls a SOAP web method
- **Web Service Scope** — Configures SOAP service connection

---

## 15. Credential Management (Assets & Vault)

| Feature | Description |
|---|---|
| **Orchestrator Assets (Credentials)** | Stores encrypted username/password pairs |
| **Get Credential Activity** | Retrieves credentials at runtime |
| **Windows Credential Manager** | Read/write Windows Credential Store |
| **CyberArk Integration** | Fetches passwords from CyberArk PAM vault |
| **HashiCorp Vault** | Retrieves secrets from HashiCorp Vault |
| **BeyondTrust Integration** | Connects to BeyondTrust password safe |
| **Azure Key Vault** | Reads secrets from Azure Key Vault |
| **SecureString Type** | Stores passwords as in-memory secure strings |
| **Encrypt Text** | Encrypts text with a secret key |
| **Decrypt Text** | Decrypts previously encrypted text |

---

## 16. Control Flow & Logic

| Activity | Description |
|---|---|
| **If / Else If / Else** | Standard conditional branching |
| **Switch** | Multi-branch selection (like switch/case) |
| **While** | Loops while a condition is true |
| **Do While** | Executes body at least once, then checks condition |
| **For Each** | Iterates over a collection (list, array, DataTable rows) |
| **For Each Row in Data Table** | Row-by-row iteration over a DataTable |
| **Repeat Number of Times** | Simple counter-based loop |
| **Parallel** | Executes multiple branches simultaneously |
| **Parallel For Each** | Processes collection items in parallel |
| **Break** | Exits the current loop |
| **Continue** | Skips to the next loop iteration |
| **Return** | Returns a value from a workflow |
| **Throw** | Throws an exception |
| **Try / Catch / Finally** | Structured exception handling |
| **Retry Scope** | Retries child activities on failure |
| **Delay** | Pauses execution for a specified time |
| **Comment** | Non-executing documentation block |
| **Sequence** | Groups activities into a sequential flow |
| **Flowchart** | Visual decision-flow diagram |
| **State Machine** | Manages state transitions (used in REFramework) |

---

## 17. Data Manipulation & Collections

### DataTable Operations
| Activity | Description |
|---|---|
| **Build Data Table** | Creates a DataTable with defined columns |
| **Add Data Row** | Appends a row to a DataTable |
| **Remove Data Row** | Removes a row from a DataTable |
| **Get Row Item** | Gets a cell value from a DataRow |
| **Set Row Item** | Sets a cell value in a DataRow |
| **Filter Data Table** | Filters rows matching specified conditions |
| **Sort Data Table** | Sorts a DataTable by columns |
| **Join Data Tables** | SQL-style inner/left/full join of two tables |
| **Lookup Data Table** | VLOOKUP-style search returning a value |
| **Merge Data Table** | Merges two DataTables (union) |
| **Clear Data Table** | Removes all rows from a DataTable |
| **Remove Duplicate Rows** | Deduplicates a DataTable |
| **Get Row Count** | Returns count of rows |
| **Output Data Table** | Converts DataTable to formatted string |
| **Select (LINQ on DataTable)** | LINQ-based query on DataTable rows |

### List / Array / Dictionary Operations
| Operation | Description |
|---|---|
| **Add to Collection** | Adds an item to a List or collection |
| **Remove from Collection** | Removes an item from a List |
| **Clear Collection** | Empties a collection |
| **Exists in Collection** | Checks membership in a collection |
| **Initialize Collection** | Declares and initializes List/Array |
| **Dictionary Add** | Adds a key-value pair to a Dictionary |
| **Dictionary Remove** | Removes a key from a Dictionary |
| **Dictionary Contains Key** | Checks if a key exists |
| **Multiple Assignment** | Assigns values to multiple variables at once |

---

## 18. String & Regex Operations

| Feature | Description |
|---|---|
| **Trim** | Removes whitespace from start/end |
| **Split** | Splits string by delimiter |
| **Replace** | Replaces substrings |
| **Contains** | Checks if string contains a substring |
| **StartsWith / EndsWith** | Checks string prefix/suffix |
| **Substring** | Extracts a portion of a string |
| **Length** | Returns string character count |
| **ToUpper / ToLower** | Changes string case |
| **IndexOf** | Finds position of a substring |
| **PadLeft / PadRight** | Pads string with characters |
| **Format String** | String interpolation with String.Format |
| **Matches (Regex)** | Finds all regex matches in a string |
| **Is Match (Regex)** | Returns True/False for regex pattern match |
| **Replace (Regex)** | Replaces substrings using regex patterns |
| **Concat** | Concatenates multiple strings |
| **Join** | Joins a list into a delimited string |

---

## 19. Date & Time Handling

| Feature | Description |
|---|---|
| **Now** | `DateTime.Now` — current local date and time |
| **Today** | `DateTime.Today` — current date at midnight |
| **UtcNow** | `DateTime.UtcNow` — current UTC time |
| **AddDays / AddMonths / AddYears** | Date arithmetic |
| **AddHours / AddMinutes / AddSeconds** | Time arithmetic |
| **ToString (Date Format)** | Formats date as string (e.g., "dd/MM/yyyy") |
| **Parse / ParseExact** | Parses a string into a DateTime |
| **Subtract** | Calculates difference between two dates (TimeSpan) |
| **DayOfWeek** | Returns the day of the week |
| **DayOfYear** | Returns day number within the year |
| **Compare Dates** | Compares two DateTime values |
| **Business Day Check** | Custom logic to skip weekends/holidays |

---

## 20. User Interaction & Notifications

| Activity | Description |
|---|---|
| **Message Box** | Shows a popup message to the user |
| **Input Dialog** | Prompts user to enter text/number |
| **Form Designer** | Creates custom input forms with multiple fields |
| **Pick Branch** | Triggers on first occurring event from multiple |
| **Wait for Download** | Waits for a file download to complete |
| **Write Line** | Writes to the Output/Console panel |
| **Log Message** | Logs a message at a specified level |
| **Notify** | Sends toast notification (UiPath Assistant) |
| **Display Toast** | Shows a Windows toast notification |
| **Desktop Notification** | Shows a system tray notification |

---

## 21. Image & Computer Vision Automation

| Activity | Description |
|---|---|
| **Computer Vision Scope** | Connects to UiPath AI Computer Vision server |
| **CV Click** | Clicks elements identified by CV model |
| **CV Type** | Types text after CV-based element identification |
| **CV Get Text** | Extracts text using Computer Vision |
| **CV Anchor** | Identifies elements relative to another CV element |
| **CV Check** | Checks checkboxes with Computer Vision |
| **CV Select** | Selects from dropdowns using CV |
| **CV Scroll** | Scrolls based on CV element position |
| **Image Exists** | Detects if a given image exists on screen |
| **Find Image** | Returns position/bounds of a detected image |
| **Click Image** | Clicks at the detected image location |
| **Take Screenshot** | Captures current screen to image file |
| **Highlight** | Draws highlight rectangle on screen region |

---

## 22. Terminal / Mainframe Automation

| Activity | Description |
|---|---|
| **Open Terminal Session** | Opens connection to a terminal emulator |
| **Send Control Key** | Sends terminal control keys (Enter, Tab, F-keys) |
| **Set Field** | Sets value in a terminal input field |
| **Get Text (Terminal)** | Reads text from a terminal screen position |
| **Get Field** | Reads a terminal input field value |
| **Wait Text (Terminal)** | Waits for specific text to appear on terminal |
| **Navigate (Terminal)** | Moves cursor to screen coordinates |
| **Disconnect** | Closes terminal session |

### Supported Terminals
- IBM 3270 (TN3270 / EHLLAPI)
- IBM 5250 (AS/400 / iSeries)
- VT100 / VT220 / ANSI terminals
- Attachmate Reflection, Extra!, IBM Personal Communications
- BlueZone, RUMBA terminal emulators

---

## 23. Word Document Automation

| Activity | Description |
|---|---|
| **Read Text from Word** | Extracts text content from a `.docx` file |
| **Replace Text in Word** | Find-and-replace text in a Word document |
| **Insert Text in Word** | Inserts text at a bookmark or position |
| **Read Bookmarks** | Reads all bookmark names and values |
| **Set Bookmark Content** | Sets content at a named bookmark |
| **Add Picture to Document** | Inserts an image into the document |
| **Export to PDF** | Saves a Word document as PDF |
| **Get Document Metadata** | Reads Word document properties |
| **Accept/Reject Changes** | Handles tracked changes in documents |
| **Merge Documents** | Combines multiple Word files into one |
| **Add Header/Footer** | Inserts header or footer content |

---

## 24. PowerPoint Automation

| Activity | Description |
|---|---|
| **Use PowerPoint Presentation** | Opens a `.pptx` file for manipulation |
| **Add Text to Slide** | Writes text to a slide placeholder or text box |
| **Add Image to Slide** | Inserts an image onto a slide |
| **Add Shape** | Adds a shape to a slide |
| **Delete Slide** | Removes a slide from the presentation |
| **Copy Slide** | Duplicates an existing slide |
| **Save Presentation** | Saves the modified presentation |
| **Export to PDF** | Exports slides as a PDF file |

---

## 25. Process Mining & Task Capture

### Task Mining
| Feature | Description |
|---|---|
| **Task Capture** | Records user actions to build PDD (Process Definition Document) |
| **Task Mining** | Analyses user desktop recordings to identify automation opportunities |
| **Process Map** | Visual flowchart generated from recorded tasks |
| **Automation Opportunity Score** | Rates how automatable a recorded process is |

### Process Mining
| Feature | Description |
|---|---|
| **Process Discovery** | Mines event logs from systems to map as-is processes |
| **Conformance Checking** | Compares actual vs. expected process flow |
| **Bottleneck Analysis** | Identifies slow steps in a process |
| **Root Cause Analysis** | Traces causes of process deviations |
| **KPI Dashboards** | Monitors process performance indicators |

---

## 26. Testing & Debugging Tools

### UiPath Test Suite
| Feature | Description |
|---|---|
| **Test Case** | Defines a unit test for a workflow |
| **Given / When / Then** | BDD-style test structure |
| **Verify Expression** | Asserts that a value equals expected result |
| **Verify Expression With Operator** | Assert with operators (equals, contains, etc.) |
| **Verify Control Attribute** | Asserts UI element attribute value |
| **Mock Application** | Mocks external system interactions during tests |
| **Test Data Queues** | Manages parameterized test data |
| **Test Runner** | Executes test cases from Orchestrator or Studio |
| **API Test Case** | Tests API calls with assertions |

### Debugging Tools (UiPath Studio)
| Feature | Description |
|---|---|
| **Breakpoints** | Pauses execution at a specific activity |
| **Step Into / Over / Out** | Granular step-through debugging |
| **Call Stack** | Shows the current call hierarchy |
| **Locals Panel** | Displays all variable values at current breakpoint |
| **Immediate Panel** | Evaluates expressions during debug pause |
| **Watch Panel** | Monitors specific variables during execution |
| **Highlight Current Activity** | Shows which activity is executing |
| **Slow Step** | Executes with visual delay for observation |
| **Profile Execution** | Measures time spent per activity |

---

## 27. AI Center & Machine Learning Integration

| Feature | Description |
|---|---|
| **ML Model Deploy** | Deploys a trained ML model to AI Center |
| **ML Skill Activity** | Calls a deployed ML model from Studio |
| **ML Package** | Bundles model code for deployment |
| **Training Pipeline** | Automated retraining on new data |
| **AI Fabric (Legacy)** | Previous version of AI Center |
| **Prediction** | Sends data to ML model; receives prediction result |
| **Label Data** | Annotates training data for ML models |
| **Model Versioning** | Manages multiple versions of deployed models |
| **Out-of-Box ML Models** | Pre-built models: sentiment analysis, NER, classification |
| **Autopilot for Automation** | AI-suggested automation using natural language |

---

## 28. Action Center & Human-in-the-Loop

| Feature | Description |
|---|---|
| **Create Form Task** | Creates a task with a custom form for human review |
| **Wait for Form Task** | Pauses automation until a human completes the task |
| **Get Form Task Data** | Retrieves data filled in by a human |
| **Forward Task** | Reassigns a task to another user or group |
| **Suspend** | Pauses a process and waits for external input |
| **Resume** | Resumes a previously suspended job |
| **External Task** | Triggers action in an external ticketing system |
| **Task Catalog** | Stores reusable form templates |
| **Task Priority** | Sets urgency level for human review tasks |
| **Task SLA** | Sets deadline for human task completion |
| **Document Validation Task** | Routes document extraction for human validation |

---

## 29. Triggers & Scheduling

### Orchestrator Triggers
| Trigger Type | Description |
|---|---|
| **Time Trigger** | Starts a job on a cron schedule |
| **Queue Trigger** | Starts a job when queue items reach a threshold |
| **File Trigger (Storage)** | Fires when a file appears in Storage Bucket |
| **API Trigger (Webhook)** | Fires on incoming HTTP request |
| **Process Trigger** | Fires based on another process completing |

### Studio File / Event Triggers
| Activity | Description |
|---|---|
| **File System Trigger** | Watches a folder for file create/modify/delete |
| **Outlook Trigger** | Fires when a new email arrives |
| **Asset Trigger** | Fires when an Orchestrator Asset value changes |
| **System Event Trigger** | Responds to Windows system events |
| **User Event Trigger** | Responds to mouse or keyboard events |

---

## 30. Logging & Error Handling

### Logging
| Activity / Feature | Description |
|---|---|
| **Log Message** | Logs at Trace, Info, Warning, Error, Fatal levels |
| **Write Line** | Prints to the Output panel (development only) |
| **Add Log Fields** | Appends custom key-value pairs to log entries |
| **Orchestrator Logs** | Centralized log storage and filtering in Orchestrator |
| **Elasticsearch Integration** | Routes logs to Elasticsearch for analysis |
| **Splunk Integration** | Routes logs to Splunk SIEM |
| **Application Insights** | Sends telemetry to Azure Application Insights |

### Error Handling
| Pattern | Description |
|---|---|
| **Try / Catch / Finally** | Standard exception block; catches specific or general exceptions |
| **Throw** | Raises a custom or system exception |
| **Retry Scope** | Retries a block N times with optional delay |
| **Global Exception Handler** | Handles uncaught exceptions at process level |
| **Business Rule Exception** | Marks expected failures (no retry, not a bug) |
| **System Exception** | Unexpected system/app failures (eligible for retry) |
| **Custom Exception** | User-defined exception types |
| **Continue on Error** | Property to skip failed activity and continue |

---

## 31. Workflow Invocation & Reusability

| Activity | Description |
|---|---|
| **Invoke Workflow File** | Calls another `.xaml` workflow file |
| **Invoke Process** | Triggers a published Orchestrator process |
| **Run Local Process** | Runs a process from local file system |
| **Import Arguments** | Passes In/Out arguments between workflows |
| **Library** | Reusable activity package published to feed |
| **Custom Activities (Library)** | Packaged workflow logic wrapped as an activity |
| **Template** | Pre-built workflow template for common patterns |
| **Snippet** | Small reusable workflow fragment |
| **Workflow Analyzer** | Validates workflow against best-practice rules |

---

## 32. Windows Clipboard & Keyboard Shortcuts

| Activity | Description |
|---|---|
| **Set to Clipboard** | Writes text to Windows clipboard |
| **Get from Clipboard** | Reads current clipboard content |
| **Send Hotkey** | Sends keyboard shortcuts (Ctrl+C, Ctrl+V, etc.) |
| **Key Press** | Simulates a single key press |
| **Type Into** | Types a string character by character |
| **Set Text** | Sets text without simulating keystrokes |
| **Shortcut Keys** | Alt, Ctrl, Shift, Win combinations |

---

## 33. FTP / SFTP Automation

| Activity | Description |
|---|---|
| **Connect to FTP** | Connects to FTP or SFTP server |
| **Upload File (FTP)** | Uploads a local file to FTP server |
| **Download File (FTP)** | Downloads a file from FTP server |
| **Get Files (FTP)** | Lists files in an FTP directory |
| **Move File (FTP)** | Moves file within FTP server |
| **Delete File (FTP)** | Deletes file from FTP server |
| **Create Directory (FTP)** | Creates a new FTP directory |
| **Delete Directory (FTP)** | Removes an FTP directory |
| **Disconnect FTP** | Closes FTP connection |

### Supported Protocols
- FTP (File Transfer Protocol)
- FTPS (FTP over SSL/TLS)
- SFTP (SSH File Transfer Protocol)

---

## 34. SharePoint Automation

| Activity | Description |
|---|---|
| **SharePoint Application Scope** | Authenticates and connects to SharePoint |
| **Upload File to SharePoint** | Uploads document to a SharePoint library |
| **Download File from SharePoint** | Downloads a document from SharePoint |
| **Get Files from SharePoint** | Lists files in a SharePoint folder |
| **Create SharePoint List Item** | Creates a new item in a SharePoint list |
| **Read SharePoint List** | Reads items from a SharePoint list |
| **Update SharePoint List Item** | Updates a field in a list item |
| **Delete SharePoint List Item** | Deletes an item from a SharePoint list |
| **Move SharePoint File** | Moves file between SharePoint locations |
| **Copy SharePoint File** | Copies file to another SharePoint location |

---

## 35. Salesforce Automation

| Activity | Description |
|---|---|
| **Salesforce Application Scope** | Connects to Salesforce using OAuth / credentials |
| **Create Record** | Creates a new Salesforce record (Lead, Contact, etc.) |
| **Get Record** | Retrieves a Salesforce record by ID |
| **Update Record** | Updates fields on a Salesforce record |
| **Delete Record** | Deletes a Salesforce record |
| **Execute SOQL Query** | Runs SOQL queries; returns DataTable |
| **Upload File to Salesforce** | Uploads attachment or Chatter file |
| **Get Files from Salesforce** | Lists Salesforce ContentDocument files |
| **Run Salesforce Flow** | Triggers a Salesforce Flow |
| **Send Email via Salesforce** | Sends email through Salesforce email service |

---

## 36. Google Workspace Automation

### Google Sheets
| Activity | Description |
|---|---|
| **Read Range (Sheets)** | Reads cell range into DataTable |
| **Write Range (Sheets)** | Writes DataTable to a Sheets range |
| **Append Rows (Sheets)** | Appends data to a Google Sheet |
| **Clear Range (Sheets)** | Clears cells in a range |
| **Get Sheet Names** | Returns list of sheet tabs |

### Gmail
| Activity | Description |
|---|---|
| **Get Gmail Messages** | Reads Gmail inbox with filters |
| **Send Gmail Message** | Sends email via Gmail API |
| **Reply to Gmail** | Replies within a Gmail thread |
| **Move Gmail Message** | Moves email between Gmail labels |
| **Label Gmail Message** | Applies label to a Gmail message |

### Google Drive
| Activity | Description |
|---|---|
| **Upload File (Drive)** | Uploads file to Google Drive |
| **Download File (Drive)** | Downloads file from Google Drive |
| **List Files (Drive)** | Lists files matching search criteria |
| **Create Folder (Drive)** | Creates a new Drive folder |
| **Move File (Drive)** | Moves file to another Drive folder |

---

## 37. Microsoft 365 / Teams / OneDrive

### Microsoft Teams
| Activity | Description |
|---|---|
| **Send Teams Message** | Posts a message to a Teams channel or chat |
| **Create Teams Channel** | Creates a new channel in a Team |
| **Get Teams Messages** | Reads messages from a Teams channel |
| **Send Adaptive Card** | Posts an interactive Adaptive Card |
| **Add Team Member** | Adds a user to a Microsoft Team |

### OneDrive
| Activity | Description |
|---|---|
| **Upload File (OneDrive)** | Uploads file to OneDrive |
| **Download File (OneDrive)** | Downloads file from OneDrive |
| **List Files (OneDrive)** | Lists OneDrive folder contents |
| **Move/Copy File (OneDrive)** | Relocates files in OneDrive |
| **Create Folder (OneDrive)** | Creates a new OneDrive folder |

### Microsoft 365 (Graph API)
| Activity | Description |
|---|---|
| **Microsoft 365 Scope** | Authenticates with Microsoft Graph API |
| **Calendar Events** | Create, read, update, delete calendar events |
| **User Management** | Get/update Azure AD user profiles |
| **Planner Tasks** | Create and manage Microsoft Planner tasks |

---

## 38. UiPath Apps & Integration Service

### UiPath Apps
| Feature | Description |
|---|---|
| **App Builder** | No-code UI app builder for attended triggers |
| **Submit Button** | Triggers a UiPath process from an App |
| **App Variables** | Passes data between App UI and automation |
| **App Themes** | Branding/style customization |

### Integration Service
| Feature | Description |
|---|---|
| **Connectors** | Pre-built connectors for 100+ cloud apps |
| **Event Triggers** | Start processes from external app events |
| **Connection Management** | Manages OAuth/API connections centrally |
| **Supported Systems** | Salesforce, ServiceNow, Workday, SAP, Jira, DocuSign, Zendesk, HubSpot, NetSuite, and more |

---

## 39. Attended vs Unattended Automation

### Attended Automation
| Feature | Description |
|---|---|
| **UiPath Assistant** | Desktop tray app to launch attended bots |
| **Triggered by User** | Bot runs on user's machine, user is present |
| **Picture-in-Picture** | Bot runs in a virtual session alongside user |
| **Automating Active Window** | Works on the window the user currently has open |
| **Personal Workspace** | User's own Orchestrator space for attended bots |

### Unattended Automation
| Feature | Description |
|---|---|
| **Robot Service** | Windows service running bots without user present |
| **Headless Mode** | Runs browser/apps without visible UI |
| **Scheduled Execution** | Triggered by Orchestrator time/event triggers |
| **High-Density Robots** | Multiple unattended robots per machine |
| **Machine Templates** | Configures robot pools with shared settings |

---

## 40. Security & Governance

### Security Features
| Feature | Description |
|---|---|
| **Encrypted Arguments** | Hides sensitive values passed between workflows |
| **SecureString** | In-memory encrypted string type for passwords |
| **Credential Assets** | Encrypted credential storage in Orchestrator |
| **IP Allowlisting** | Restricts Orchestrator access by IP |
| **RBAC (Role-Based Access Control)** | Controls what each user/robot can see and do |
| **Audit Logs** | Tracks all Orchestrator activity |
| **Network-Level Encryption** | TLS/SSL for all robot-Orchestrator communication |
| **On-Premises Orchestrator** | Full data sovereignty with self-hosted setup |
| **Data Residency** | Cloud region selection for compliance |

### Governance Features
| Feature | Description |
|---|---|
| **Governance Portal** | Centralizes policies across UiPath products |
| **Policy Management** | Enforces allowed/blocked features per tenant |
| **Workflow Analyzer Rules** | Enforces coding standards automatically |
| **Package Management (Feeds)** | Controls which activity packages can be used |
| **Environment Separation** | DEV / TEST / PROD environments in Orchestrator |
| **Digital Signature Verification** | Ensures workflow packages are not tampered |
| **Insights (Analytics)** | Dashboard for ROI, bot performance, error rates |
| **Automation Ops** | Center of Excellence governance tool |
| **AutomationHub** | Idea management and pipeline tracking for COE |

---

## Quick Reference: Common Enterprise Bot Patterns

| Business Use Case | Key UiPath Features Used |
|---|---|
| Invoice Processing | PDF Extraction, Document Understanding, Excel Write, ERP Integration |
| Email Triage & Response | Get Outlook/IMAP Mail, Conditions, Send Mail, Queue Add |
| SAP Data Entry | SAP Scope, Type Into, Click, Read Excel, Error Handling |
| HR Onboarding | Web Automation, Excel Read, Email Send, SharePoint Upload |
| Report Generation | Excel Read/Write, DataTable Join, PDF Export, Email Send |
| Bank Reconciliation | PDF Read, Excel Operations, Database Query, DataTable Comparison |
| Purchase Order Matching | Document Understanding, ERP Web/SAP, Queue Processing |
| Customer Portal Updates | Web Browser, Login, Form Fill, Screenshot, Error Retry |
| Data Migration | Database Read, API POST, Excel Source, Logging, Validation |
| Compliance Reporting | SharePoint/OneDrive Read, Excel Aggregation, Email Distribution |

---

*Document created for enterprise teams building UiPath automation bots.*  
*Covers UiPath Studio, Orchestrator, AI Center, Document Understanding, and Integration Service.*
