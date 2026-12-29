-- never send data to B&O from a copy of the production database: disable the API,
-- leave the production environment and drop the credentials
UPDATE res_company
   SET b_and_o_api_active = false,
       b_and_o_api_environment = 'test',
       b_and_o_api_key = NULL,
       b_and_o_api_id = NULL;
