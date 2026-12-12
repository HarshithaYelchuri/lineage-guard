select
    n.loan_id,
    n.asset_class,
    n.outstanding_amt,
    case n.asset_class
        when 'LOSS' then 1.00
        when 'DOUBTFUL' then 0.50
        when 'SUBSTANDARD' then 0.15
        else 0.004
    end as provision_rate,
    n.outstanding_amt * provision_rate as provision_amt
from npa_classification n
