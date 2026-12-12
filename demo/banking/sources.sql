-- Fictional loan-risk warehouse. All tables and data are synthetic.

create table customers (
    customer_id   integer,
    full_name     varchar,
    segment       varchar,   -- RETAIL, SME, CORPORATE
    kyc_status    varchar,
    branch_code   varchar,
    onboarded_on  date
);

create table loans (
    loan_id          integer,
    customer_id      integer,
    product_code     varchar,
    branch_code      varchar,
    sanctioned_amt   decimal(18, 2),
    outstanding_amt  decimal(18, 2),
    interest_rate    decimal(6, 4),
    disbursed_on     date,
    maturity_on      date,
    status           varchar   -- ACTIVE, CLOSED, WRITTEN_OFF
);

create table loans_archive (
    loan_id          integer,
    customer_id      integer,
    product_code     varchar,
    branch_code      varchar,
    sanctioned_amt   decimal(18, 2),
    outstanding_amt  decimal(18, 2),
    interest_rate    decimal(6, 4),
    disbursed_on     date,
    maturity_on      date,
    status           varchar
);

create table repayments (
    repayment_id  integer,
    loan_id       integer,
    due_on        date,
    paid_on       date,
    due_amt       decimal(18, 2),
    paid_amt      decimal(18, 2)
);

create table collateral (
    collateral_id    integer,
    loan_id          integer,
    collateral_type  varchar,
    market_value     decimal(18, 2),
    valued_on        date
);

create table branches (
    branch_code  varchar,
    branch_name  varchar,
    region       varchar
);

create table products (
    product_code  varchar,
    product_name  varchar,
    asset_class   varchar,
    risk_weight   decimal(5, 2)
);
