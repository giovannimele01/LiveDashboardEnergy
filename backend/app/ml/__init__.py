"""Day-ahead forecast of the national load (see docs/specs/0002-forecasting-mlops.md).

Every day at 10:00 Europe/Rome the model predicts all the hours of the next day. The
package reads its inputs only from the database (or from frames with the same shape): it
does not import `api` nor `ingestion`, and it does not know whether the data is simulated.
"""
