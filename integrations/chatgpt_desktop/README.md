# Watson Reader for ChatGPT Desktop

1. Install the [native Watson client](../native_view/) first. The same Mac user must already have working Watson access and Python 3.9 or newer.
2. Run `python3 -I -B install.py` from this directory. It adds an available local plugin to your personal marketplace and backs up an existing catalog. It leaves app permissions unchanged.
3. Relaunch ChatGPT Desktop. In Plugins, choose your local marketplace and install **watson-reader**. Use a local session. Review any app permissions before accepting.
4. In a new chat, ask “@watson-reader use get_memory_brief for the byb-shared-memory project to check the rule about approving an email draft. Give its source capture ID and policy version. Take no action.” Verify a real tool call and compare the result against Watson.

The tool exposes only the local client's read path. Queries and results go to Watson and your active chat. It never copies credentials into the plugin. If a validated response exceeds 48,000 UTF-8 bytes, the tool returns an error without the policy text. Use the full Watson CLI in Codex for large packets. Disable or uninstall the plugin in ChatGPT Desktop to stop using it.

[Local plugin installation](https://developers.openai.com/plugins/build/plugins) requires a supported desktop app. On mobile, [Remote](https://developers.openai.com/blog/mastering-codex-remote-for-engineering) can run a supported desktop Codex chat on a connected Mac. Ordinary mobile chat cannot run this local plugin.
