import sys
from awsglue.transforms import *
from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext
from awsglue.context import GlueContext
from awsglue.job import Job

## @params: [JOB_NAME, MONGO_CONNECTION_NAME, MONGO_DATABASE, MONGO_COLLECTION]
args = getResolvedOptions(sys.argv, [
    'JOB_NAME',
    'MONGO_CONNECTION_NAME',
    'MONGO_DATABASE',
    'MONGO_COLLECTION',
])

sc = SparkContext()
glueContext = GlueContext(sc)
spark = glueContext.spark_session
job = Job(glueContext)
job.init(args['JOB_NAME'], args)

connection_name = args['MONGO_CONNECTION_NAME']
database = args['MONGO_DATABASE']
collection = args['MONGO_COLLECTION']

# Use Glue's create_dynamic_frame.from_options with a Glue Connection (MongoDB type)
# The connection must be pre-created in AWS Glue Console with the MongoDB URI and credentials
dynamic_frame = glueContext.create_dynamic_frame.from_options(
    connection_type="mongodb",
    connection_options={
        "connectionName": connection_name,
        "database": database,
        "collection": collection,
    }
)

df = dynamic_frame.toDF()
df.printSchema()
df.show(5)

job.commit()
