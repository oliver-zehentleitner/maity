### Changed

- hub: the leave of an agent profile on an owner change is removed from the hub until the owner-change feature exists (`cross_chats.owner_changed`, `restricted.owner_changed` and their tests); no route called either, and the two doc passages that described the leave now say it is not built yet (tsk-sjq1h8tf6nmy).
- hub: the unused `conn` and `project_id` arguments of three inbox helpers, a dead branch in the group-chat participant limit, and the forwarding `cross_chats.message_view` are gone; the conversation reader helper is public for the attachment routes and `conversation_list.__all__` names what the routes use. Behaviour is unchanged (tsk-sjq1h8tf6nmy).
