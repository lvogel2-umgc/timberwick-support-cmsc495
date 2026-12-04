Author: Luke Vogel

# User Manual

Timberwick Support has two sides in one web app:

- **Customers** chat with the Timberwick Assistant and, when needed, a support agent.
- **Support agents** and **support leads** work tickets, maintain the knowledge base, and watch
  how the assistant is doing.

Open the app at the address your administrator gives you. To run it yourself, double-click
`easystart.bat` (Windows) or `easystart.command` (macOS) and it opens at http://localhost:8000.
It works in current versions of Chrome, Edge, Firefox, and Safari, on desktop and mobile, and
follows your device's light or dark mode.

## Signing in

1. Enter your email and password and select **Sign in**.
2. New customers select **New here? Create an account**, then enter a name, email, and a
   password of at least 10 characters.
3. On demo installations, the **Demo accounts** box fills in a demo account for you.

You stay signed in for up to 7 days on the same browser, even after closing the tab. Select
the **sign-out** icon in the top right corner to sign out; this also ends the saved session.

For security, after 10 failed sign-in attempts in a minute you must wait briefly before
trying again.

## For customers

### Asking a question

Type in the message box at the bottom and press **Enter** (use **Shift+Enter** for a new
line), or pick one of the suggested questions on a new conversation.

The assistant replies in a few moments. Under each answer you may see:

| Label | Meaning |
|---|---|
| **Article button** (book icon) | The approved help article the answer came from. Select it to read the full article. |
| **Approved article** | The answer is the article's approved text. |
| **AI-written from approved articles** | Claude wrote a short answer using only approved articles (when enabled). |
| **From your account** | The answer comes from your own order or rewards record. |
| **Confidence 87%** | How likely the assistant is to have picked the right article. Below 60%, it hands you to a person instead of guessing. |

The assistant remembers what you asked earlier in the same conversation, so follow-ups such
as "what about used gear?" work.

### Order status and rewards

Ask "Where is my order?" for your recent orders, or include the order number, as in "When will
TW-10482 arrive?". Ask "How many rewards points do I have?" for your Trailhead Rewards balance.
The assistant only sees order status, carrier, tracking number, delivery date, and item names;
never your address or payment details.

The assistant cannot change orders, addresses, passwords, or payment methods. Asking for any
account change connects you with an agent.

### Talking to a person

Select **Talk to a person** at any time, or just ask ("Can I talk to someone?"). You also get
a person automatically when the assistant is not sure of the answer.

- You get a ticket number, and a banner shows the ticket's status.
- While you wait, anything you type is added to the ticket for the agent.
- The agent's replies appear right in the chat with their name, without refreshing.
- When the agent resolves the ticket you are told, and the assistant takes over again.

### Rating answers

Select the thumbs-up or thumbs-down under an answer. Ratings help the support team improve
the help articles. You can change your rating at any time.

### Your conversations

Every conversation is listed on the left, newest first; an amber dot means an agent is
involved. Select one to reopen it, or select **New conversation** to start fresh. On a phone,
the list is hidden to save space.

### Help center

Select **Help center** to browse or search every approved help article without chatting.

## For support agents

Agents land on the **Tickets** tab. The top bar also has **Knowledge base** and **Insights**.

### Tickets

The left column lists tickets from your queues, newest first. Each card shows the customer,
their question, the status, the queue, and why it escalated. A red edge marks **high
priority** (the customer sounded frustrated, or asked for an account change).

Use the filters to show open, assigned, resolved, or all tickets, and to pick a single queue.
The list refreshes every few seconds.

| Queue | Typical topics |
|---|---|
| General | Store information, anything not covered elsewhere |
| Orders | Shipping, tracking, order changes, missing orders |
| Returns | Returns, refunds, exchanges, gifts |
| Products | Sizing, gear advice, warranties, repairs |
| Accounts | Passwords, emails, payment methods (support leads only by default) |

### Working a ticket

Select a ticket to open it:

- **Conversation:** everything the customer and the assistant said, with the assistant's
  sources and confidence, and the customer's answer ratings.
- **Customer:** name, email, rewards, and recent orders with tracking numbers.
- **Ticket actions:**
  - **Claim ticket** assigns it to you. Replying to an open ticket also claims it.
  - **Release to queue** un-assigns it so a teammate can take it.
  - **Move** sends it to another queue (it returns to open there).
  - **Resolve** closes it. The customer is told, and the assistant handles new messages again.
    Resolved tickets cannot be reopened; a new question creates a new ticket.
- **Reply:** type and select **Send reply** (or **Ctrl+Enter**). The customer sees it at once.

### Knowledge base

The assistant only answers from **approved** articles. Anyone on the support team can suggest
changes; a support lead approves them.

1. Select **New article**, or **Suggest edit** on an approved article.
2. Enter a title, a category, the answer text (written as the customer should read it), and
   example questions, one per line. Example questions are how customers might ask; they help
   the assistant find the article.
3. Select **Save draft** or **Submit edit for review**. The draft appears under **Draft**.

Edits to approved articles become drafts that replace the original when approved; the
original stays live until then.

### Insights

The dashboard covers the last 7, 30, 90, or 365 days:

| Tile | Meaning |
|---|---|
| Resolved by the assistant | Share of customer messages the assistant answered without a person |
| Escalation rate | Share of conversations that needed a person |
| Rated helpful | Share of rated answers marked helpful |
| Reply latency | Median and 95th-percentile time for the assistant to answer |
| Median time to resolve | From ticket creation to resolution |
| Average confidence | Mean calibrated confidence of answers, with the hand-off threshold |

Charts show why conversations escalated, where answers came from, and ticket workload by
queue and status. Use "No approved answer" and "Low confidence" escalations to find topics
that need a new article.

## For support leads

Support leads have everything agents have, plus:

- **All queues**, including Accounts.
- **Approve** drafts in the knowledge base. You cannot approve your own drafts; another lead
  must (two-person review). Approval takes effect for the assistant immediately.
- **Reject** a draft or **Archive** an approved article. The assistant stops using archived
  articles right away. The last approved article cannot be archived.

## Privacy and security

- Passwords are stored as salted scrypt hashes, never as text.
- Customers can only see their own conversations. Agents only see conversations that have a
  ticket in one of their queues.
- The sign-in session uses a short-lived token kept only in the page's memory and a
  refresh cookie that page scripts cannot read.
- Card numbers, emails, phone numbers, and SSNs are removed from customer text before it is
  sent to an external AI model (Claude mode only).

## Common questions

**The assistant handed me to a person for a simple question.** It does that whenever it is
less than 60% sure, so it never guesses. An agent will answer, and the support team can add
an article so it answers next time.

**"You're going a little fast."** You sent more than 30 messages in a minute. Wait a moment.

**"Your session ended. Please sign in again."** Your saved session expired (after 7 days) or
was ended from another tab. Sign in again.

**I sent a message but saw an error.** Select **Retry** under the message. Retrying never
creates a duplicate message.
