# Privacy and security

DotPort processes configurations locally. It has no account, telemetry, external API, or cloud storage. The UI listens on IPv4 loopback and checks the request host and write origin. It is not a way to share access remotely or an authentication boundary against other local programs. Stop the server when you finish.

The fixed catalog excludes dedicated credential, history, and session stores. Checks on symlink destinations also disallow known store paths during transfer. Heuristics block common credential assignments, key markers, some token formats, and embedded URL passwords. Privacy hints flag some private hostnames, usernames, and local path patterns. These checks can miss sensitive data or flag harmless examples. Always review the selected text before sharing and keep credentials in separate stores. DotPort does not anonymize or redact text.

ZIPs and backups are **not encrypted**. Exported files (or the legacy v1 manifest's inline text) can contain user names, file paths, Git identities, and hosts. Store and send the archive privately, and adjust machine-specific paths on the destination. DotPort never executes imported content, but your shell or tools may later interpret commands, includes, or hooks in their settings. Only import files you trust and can review.
