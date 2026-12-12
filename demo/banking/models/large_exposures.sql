select *
from customer_exposure
where total_net_exposure > 10000000
qualify row_number() over (partition by segment order by total_net_exposure desc) <= 20
