class AccountWalletError(Exception):
    """An expected Accounts and Wallet business error."""


class NotFound(AccountWalletError):
    pass


class Conflict(AccountWalletError):
    pass


class InsufficientFunds(Conflict):
    pass


class InvalidAmount(AccountWalletError):
    pass
