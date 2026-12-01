"""Mail module: the person's own mailboxes over IMAP, POP3 with SMTP, and outlook.com.

The accounts are configured in the workplace for now (`mail_accounts` in work-db). They move to
papaia Me and the core's connection registry later, and reading may move to a mail-and-calendar
tool server (concept D11, WORK-P06); `Mailbox` is the seam for that.

Mail content is foreign content: it is never logged, and it reaches the model only when the
person asks for a summary or a reply draft, wrapped and labelled (concept §7.3).
"""
