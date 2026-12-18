from argparse import ArgumentParser
from getpass import getpass

from pydantic import ValidationError
from sqlalchemy.orm import Session

from accounts_wallet.accounts import create_account
from accounts_wallet.errors import Conflict
from accounts_wallet.schemas import AccountInput
from database import get_engine


def main() -> None:
    parser = ArgumentParser(description="Create a local PayLink operator account")
    parser.add_argument("role", choices=("agent", "admin", "support"))
    parser.add_argument("--name", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--phone", required=True)
    args = parser.parse_args()
    try:
        data = AccountInput(
            full_name=args.name, email=args.email, phone=args.phone, password=getpass()
        )
        with Session(get_engine()) as session, session.begin():
            user = create_account(session, role=args.role, **data.model_dump())
            user_id = user.user_id
    except ValidationError as exc:
        fields = ", ".join(
            str(error["loc"][0]) for error in exc.errors(include_input=False)
        )
        parser.error(f"Invalid account field(s): {fields}")
    except Conflict as exc:
        parser.error(str(exc))
    print(f"Created {args.role} account {user_id}")


if __name__ == "__main__":
    main()
