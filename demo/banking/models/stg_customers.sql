select
    customer_id,
    full_name as customer_name,
    segment,
    kyc_status = 'VERIFIED' as is_kyc_verified,
    branch_code,
    onboarded_on
from customers
