select
    loan_id,
    customer_id,
    product_code,
    branch_code,
    sanctioned_amt as sanctioned,
    outstanding_amt as balance,
    interest_rate,
    disbursed_on,
    maturity_on,
    status
from loans
