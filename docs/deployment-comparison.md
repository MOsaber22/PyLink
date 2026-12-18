# PayLink deployment comparison

All three options run the API, workers, mock billers, and PostgreSQL. Compare equivalent traffic, data retention, and regions when obtaining cloud prices. The table identifies the cost components and operational trade-offs.

| Option | Cost drivers | Scaling | Operational risks |
| --- | --- | --- | --- |
| Local team machine with Docker Compose | Existing hardware, electricity, storage, and team time. No cloud hosting invoice for the demo stack. | Add host resources and worker replicas on one machine. API and database share its capacity. | The machine and local database volume are single points of failure. The team manages updates, backups, and runner access. |
| Cloud VM with Docker Compose | VM uptime, persistent disk, backups, network transfer, and maintenance time. | Resize the VM first. Independent replicas require traffic routing and a shared database. | The team owns OS updates, database recovery, and network rules. Host loss affects every co-located service. |
| Managed containers and managed PostgreSQL | Container CPU and memory, database capacity and storage, backups, network transfer, and logs. | API and workers can scale independently. Measure database connections and worker contention as load increases. | Platform configuration, connectivity, and ongoing spend become dependencies. Event consumers still need durable state and idempotency. |

Local Compose fits the course demo and makes failure injection repeatable. A cloud VM keeps the Compose topology for a remote pilot. Managed containers and PostgreSQL are a candidate when independent scaling or recovery requirements justify the extra setup and costs.
