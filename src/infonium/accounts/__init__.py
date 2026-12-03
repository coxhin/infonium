import sqlalchemy

# The tables of the accounts, their sessions and the invite codes, kept in the library's file but
# made apart from the library's own tables: only with accounts on, or by the admin's commands, so
# that a library kept in single-user mode holds none of them.
account_metadata = sqlalchemy.MetaData()
